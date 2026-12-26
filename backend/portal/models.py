import re

from django.conf import settings
from django.db import models
from django.utils import timezone

END_AGE = {'boy': 12, 'girl': 18}  # support, and so the budget, ends at this age


class Institution(models.Model):
    code = models.SlugField(primary_key=True)
    name = models.CharField(max_length=100)
    district = models.CharField(max_length=60)
    area = models.CharField(max_length=60)
    phone = models.CharField(max_length=30)
    email = models.CharField(max_length=80)


class Yatim(models.Model):
    code = models.CharField(max_length=40, unique=True)
    name = models.CharField(max_length=30)  # first name and initial only
    dob = models.DateField()  # admin only
    sex = models.CharField(max_length=4, choices=[('boy', 'Boy'), ('girl', 'Girl')])
    cls = models.CharField(max_length=12)
    institution = models.ForeignKey(Institution, on_delete=models.PROTECT)
    monthly = models.PositiveIntegerField()  # what the child needs each month
    dream = models.CharField(max_length=100, blank=True)
    attendance = models.PositiveSmallIntegerField(null=True, blank=True)
    results = models.JSONField(default=list, blank=True)
    family = models.JSONField(default=dict, blank=True)  # admin only
    # a small JPEG, seen only by admins and this child's donors; photo_id is empty when there is none
    photo = models.BinaryField(blank=True, default=b'')
    photo_id = models.CharField(max_length=16, blank=True)

    @property
    def age(self):
        now = timezone.localdate()
        return now.year - self.dob.year - ((now.month, now.day) < (self.dob.month, self.dob.day))

    @property
    def age_band(self):
        """Three years wide, for visitors: 4–6, 7–9 and so on. The page groups ages the same way."""
        if self.age > 18:
            return '18+'
        low = 4 + (self.age - 4) // 3 * 3
        return f'{low}–{low + 2}'

    @property
    def level(self):
        """Primary or Secondary, for visitors. Empty when the class is not a plain number, rather than a guess."""
        number = re.fullmatch(r'(?:class|grade)?\s*(\d{1,2})(?:st|nd|rd|th)?', self.cls.strip(), re.I)
        return '' if not number else 'Primary' if int(number[1]) <= 5 else 'Secondary'

    @property
    def months(self):
        """Whole calendar months until support ends, at least 1 while it lasts. The page counts the same way."""
        now, end = timezone.localdate(), END_AGE[self.sex]
        if self.age >= end:
            return 0
        return max(1, (self.dob.year + end - now.year) * 12 + self.dob.month - now.month)

    @property
    def budget(self):
        return self.monthly * self.months


class Document(models.Model):
    """A scanned paper about a child, such as a certificate or the guardian's ID. Admins only."""
    yatim = models.ForeignKey(Yatim, on_delete=models.CASCADE)
    kind = models.CharField(max_length=20)
    name = models.CharField(max_length=80)  # the file's name when it was added
    content_type = models.CharField(max_length=20)
    size = models.PositiveIntegerField()
    data = models.BinaryField()
    added = models.DateTimeField(auto_now_add=True)


class Update(models.Model):
    yatim = models.ForeignKey(Yatim, on_delete=models.CASCADE)
    date = models.DateField()
    text = models.CharField(max_length=300)
    approved = models.BooleanField(default=False)


class Donor(models.Model):
    code = models.CharField(max_length=40, unique=True)
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    name = models.CharField(max_length=60)
    signin_code = models.CharField(max_length=128, blank=True)  # hashed, one-time
    code_issued = models.DateTimeField(default=timezone.now)  # an unused code stops working after CODE_DAYS
    self_signup = models.BooleanField(default=False)
    prefs = models.JSONField(default=list)


class Donation(models.Model):
    number = models.CharField(max_length=40, unique=True)
    date = models.DateField()
    donor = models.ForeignKey(Donor, null=True, blank=True, on_delete=models.PROTECT)
    donor_name = models.CharField(max_length=60)
    yatim = models.ForeignKey(Yatim, null=True, blank=True, on_delete=models.PROTECT)
    # given "where most needed": stays true after verification has chosen the child
    general = models.BooleanField(default=False)
    amount = models.PositiveIntegerField(null=True, blank=True)  # entered at verification
    fund_type = models.CharField(max_length=10)
    method = models.CharField(max_length=20)
    status = models.CharField(max_length=10, default='Pending')
    # what the donor says was sent; an admin checks both before the gift counts
    trx = models.CharField(max_length=30, blank=True)  # transaction ID or bank reference
    claimed = models.PositiveIntegerField(null=True, blank=True)
    cancel_reason = models.CharField(max_length=120, blank=True)  # admin only

    class Meta:
        constraints = [  # a rejected or cancelled gift frees its transaction ID, so it can be entered again
            models.UniqueConstraint(fields=['method', 'trx'], name='one_gift_per_trx',
                                    condition=~models.Q(trx='') & ~models.Q(status__in=['Rejected', 'Cancelled']))]


class Payment(models.Model):
    receipt = models.CharField(max_length=40, unique=True)
    date = models.DateField()
    yatim = models.ForeignKey(Yatim, on_delete=models.PROTECT)
    head = models.PositiveSmallIntegerField()
    amount = models.PositiveIntegerField()
    # a mistake is cancelled, never deleted: the row stays in the ledger but is not counted
    cancelled = models.BooleanField(default=False)
    cancel_reason = models.CharField(max_length=120, blank=True)  # admin only


class AdminKey(models.Model):
    """Links an admin to the authenticator app on their phone."""
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    secret = models.CharField(max_length=40)
    last_step = models.BigIntegerField(default=0)  # so a code works only once


class Attempt(models.Model):
    """Counts repeated attempts, so passwords and codes cannot be guessed by trying many."""
    key = models.CharField(max_length=64, unique=True)
    count = models.PositiveIntegerField(default=0)
    until = models.DateTimeField(db_index=True)


class AuditLog(models.Model):
    at = models.DateTimeField(auto_now_add=True)
    actor = models.CharField(max_length=150)
    action = models.CharField(max_length=40)
    detail = models.CharField(max_length=200)

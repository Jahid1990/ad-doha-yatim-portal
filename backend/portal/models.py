from django.conf import settings
from django.db import models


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
    age = models.PositiveSmallIntegerField()
    sex = models.CharField(max_length=4, choices=[('boy', 'Boy'), ('girl', 'Girl')])
    cls = models.CharField(max_length=12)
    institution = models.ForeignKey(Institution, on_delete=models.PROTECT)
    need = models.PositiveIntegerField()
    dream = models.CharField(max_length=100, blank=True)
    attendance = models.PositiveSmallIntegerField(null=True, blank=True)
    results = models.JSONField(default=list, blank=True)
    family = models.JSONField(default=dict, blank=True)  # admin only
    # a small JPEG, seen only by admins and this child's donors; photo_id is empty when there is none
    photo = models.BinaryField(blank=True, default=b'')
    photo_id = models.CharField(max_length=16, blank=True)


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


class Payment(models.Model):
    receipt = models.CharField(max_length=40, unique=True)
    date = models.DateField()
    yatim = models.ForeignKey(Yatim, on_delete=models.PROTECT)
    head = models.PositiveSmallIntegerField()
    amount = models.PositiveIntegerField()


class AuditLog(models.Model):
    at = models.DateTimeField(auto_now_add=True)
    actor = models.CharField(max_length=150)
    action = models.CharField(max_length=40)
    detail = models.CharField(max_length=200)

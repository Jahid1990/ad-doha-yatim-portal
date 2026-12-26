from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError

from portal.models import AdminKey, AuditLog


class Command(BaseCommand):
    help = 'For an admin who lost their phone: the next sign-in sets up a new authenticator app.'

    def add_arguments(self, parser):
        parser.add_argument('login')

    def handle(self, login, **options):
        user = User.objects.filter(username=login, is_staff=True).first()
        if not user:
            raise CommandError('No admin has that sign-in ID.')
        AdminKey.objects.filter(user=user).delete()
        AuditLog.objects.create(actor='server', action='reset-admin-code', detail=login[:200])
        self.stdout.write('Done. The next sign-in will show a new setup code.')

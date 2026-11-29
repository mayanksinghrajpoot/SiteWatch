from django.contrib.auth.models import User
from django.core.management.base import BaseCommand

from monitoring.models import Alert, ChecklistItem, ChecklistTemplate, Equipment, Profile, Site


DEMO_PASSWORD = "demo1234"

USERS = [
    ("admin", "Asha", Profile.ROLE_ADMIN, True),
    ("supervisor", "Ravi", Profile.ROLE_SUPERVISOR, False),
    ("inspector", "Meera", Profile.ROLE_INSPECTOR, False),
]

SITES = [
    ("North Plant", "14 Foundry Road, Pune"),
    ("Riverside Depot", "8 Wharf Lane, Pune"),
]

EQUIPMENT = [
    ("North Plant", "Boiler B-12", "B-12", Equipment.STATUS_OPERATIONAL),
    ("North Plant", "Conveyor C-4", "C-4", Equipment.STATUS_WARNING),
    ("North Plant", "Air handler AHU-2", "AHU-2", Equipment.STATUS_OPERATIONAL),
    ("Riverside Depot", "Forklift FL-9", "FL-9", Equipment.STATUS_OFFLINE),
    ("Riverside Depot", "Pump P-3", "P-3", Equipment.STATUS_CRITICAL),
]

CHECKS = [
    ("Guards and covers are in place", True),
    ("No visible leaks or drips", True),
    ("Emergency stop works", True),
    ("Area is clean and accessible", False),
    ("Labels and tags are readable", False),
    ("No unusual noise or vibration", False),
]

FORKLIFT_CHECKS = [
    ("Forks sit level and undamaged", True),
    ("Horn and brakes work", True),
    ("Charge or fuel is enough for the shift", False),
]


class Command(BaseCommand):
    help = "Create demo users, sites, machines, a checklist, and one open alert."

    def handle(self, *args, **options):
        for username, first_name, role, is_admin in USERS:
            user, _created = User.objects.get_or_create(username=username)
            user.first_name = first_name
            user.is_staff = is_admin
            user.is_superuser = is_admin
            user.set_password(DEMO_PASSWORD)
            user.save()
            user.profile.role = role
            user.profile.save(update_fields=["role"])

        sites = {}
        for name, address in SITES:
            site, _created = Site.objects.get_or_create(name=name, defaults={"address": address})
            site.address = address
            site.save(update_fields=["address"])
            sites[name] = site

        template, _created = ChecklistTemplate.objects.get_or_create(
            name="Standard equipment check",
            defaults={"description": "Used for plant machines on a round."},
        )
        forklift_template, _created = ChecklistTemplate.objects.get_or_create(
            name="Forklift check",
            defaults={"description": "Used for forklifts."},
        )
        for checklist, lines in ((template, CHECKS), (forklift_template, FORKLIFT_CHECKS)):
            for order, (text, is_critical) in enumerate(lines, start=1):
                item, _created = ChecklistItem.objects.get_or_create(
                    template=checklist,
                    text=text,
                    defaults={"is_critical": is_critical, "order": order},
                )
                item.is_critical = is_critical
                item.order = order
                item.save(update_fields=["is_critical", "order"])

        for site_name, name, code, status in EQUIPMENT:
            checklist = forklift_template if code == "FL-9" else template
            machine, created = Equipment.objects.get_or_create(
                code=code,
                defaults={
                    "site": sites[site_name],
                    "name": name,
                    "status": status,
                    "template": checklist,
                },
            )
            machine.site = sites[site_name]
            machine.name = name
            machine.template = checklist
            if created:
                machine.status = status
            machine.save(update_fields=["site", "name", "status", "template"])

        for username, _first_name, _role, _is_admin in USERS:
            user = User.objects.get(username=username)
            user.profile.sites.set(Site.objects.all())

        pump = Equipment.objects.get(code="P-3")
        Alert.objects.get_or_create(
            equipment=pump,
            message="Pump P-3: Seal leak reported before today's round",
            defaults={"severity": Alert.SEVERITY_CRITICAL},
        )

        self.stdout.write(self.style.SUCCESS("Demo data ready. Password for every account: demo1234"))

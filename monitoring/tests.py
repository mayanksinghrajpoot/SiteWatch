import io

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from PIL import Image

from monitoring.models import Alert, ChecklistItem, ChecklistTemplate, Equipment, Inspection, Profile, Site
from monitoring.services import record_inspection


def tiny_png():
    buffer = io.BytesIO()
    Image.new("RGB", (8, 8), (180, 40, 30)).save(buffer, format="PNG")
    return SimpleUploadedFile("leak.png", buffer.getvalue(), content_type="image/png")


class InspectionFlowTests(TestCase):
    def setUp(self):
        self.inspector = User.objects.create_user("inspector", password="demo1234")
        self.inspector.profile.role = Profile.ROLE_INSPECTOR
        self.inspector.profile.save()
        self.supervisor = User.objects.create_user("supervisor", password="demo1234")
        self.supervisor.profile.role = Profile.ROLE_SUPERVISOR
        self.supervisor.profile.save()
        site = Site.objects.create(name="North Plant", address="14 Foundry Road")
        self.machine = Equipment.objects.create(site=site, name="Boiler B-12", code="B-12")
        self.template = ChecklistTemplate.objects.create(name="Standard equipment check")
        self.critical = ChecklistItem.objects.create(
            template=self.template, text="No visible leaks or drips", is_critical=True, order=1
        )
        self.minor = ChecklistItem.objects.create(
            template=self.template, text="Labels and tags are readable", is_critical=False, order=2
        )

    def test_critical_fail_opens_alert_and_pass_clears_status(self):
        failed = record_inspection(
            equipment=self.machine,
            inspector=self.inspector,
            template=self.template,
            item_payload=[
                {"item": self.critical, "result": "fail", "note": "Drip at the flange"},
                {"item": self.minor, "result": "pass", "note": ""},
            ],
            notes="Round 1",
            photo=tiny_png(),
        )
        self.machine.refresh_from_db()
        self.assertEqual(failed.overall_result, Inspection.RESULT_FAIL)
        self.assertEqual(self.machine.status, Equipment.STATUS_CRITICAL)
        self.assertEqual(failed.photos.count(), 1)
        self.assertTrue(Alert.objects.filter(equipment=self.machine, acknowledged_at__isnull=True).exists())

        record_inspection(
            equipment=self.machine,
            inspector=self.inspector,
            template=self.template,
            item_payload=[
                {"item": self.critical, "result": "pass", "note": ""},
                {"item": self.minor, "result": "pass", "note": ""},
            ],
            notes="",
            photo=None,
        )
        self.machine.refresh_from_db()
        self.assertEqual(self.machine.status, Equipment.STATUS_OPERATIONAL)

    def test_live_status_and_acknowledge_permissions(self):
        self.client.login(username="inspector", password="demo1234")
        response = self.client.get("/api/live-status/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["counts"]["operational"], 1)

        blocked = self.client.post("/alerts/1/acknowledge/")
        self.assertEqual(blocked.status_code, 302)

        record_inspection(
            equipment=self.machine,
            inspector=self.inspector,
            template=self.template,
            item_payload=[
                {"item": self.critical, "result": "fail", "note": ""},
                {"item": self.minor, "result": "na", "note": ""},
            ],
            notes="",
            photo=None,
        )
        alert = Alert.objects.get(equipment=self.machine)
        self.client.login(username="supervisor", password="demo1234")
        acknowledged = self.client.post(f"/alerts/{alert.pk}/acknowledge/")
        self.assertRedirects(acknowledged, "/alerts/")
        alert.refresh_from_db()
        self.assertIsNotNone(alert.acknowledged_at)
        self.assertEqual(alert.acknowledged_by, self.supervisor)

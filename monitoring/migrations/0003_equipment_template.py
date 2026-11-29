import django.db.models.deletion
from django.db import migrations, models


def attach_templates(apps, schema_editor):
    Equipment = apps.get_model("monitoring", "Equipment")
    ChecklistTemplate = apps.get_model("monitoring", "ChecklistTemplate")
    template = ChecklistTemplate.objects.order_by("id").first()
    if template is None:
        template = ChecklistTemplate.objects.create(
            name="Standard equipment check",
            description="Used when a machine has no checklist of its own yet.",
        )
    Equipment.objects.filter(template__isnull=True).update(template_id=template.id)


class Migration(migrations.Migration):

    dependencies = [
        ("monitoring", "0002_alert_resolution_and_offline_hold"),
    ]

    operations = [
        migrations.AddField(
            model_name="equipment",
            name="template",
            field=models.ForeignKey(
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="equipment",
                to="monitoring.checklisttemplate",
            ),
        ),
        migrations.RunPython(attach_templates, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="equipment",
            name="template",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="equipment",
                to="monitoring.checklisttemplate",
            ),
        ),
    ]

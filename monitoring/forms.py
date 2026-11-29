from django import forms

from .models import ChecklistItem, ChecklistTemplate, Equipment, Site


class StyledModelForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            if isinstance(field.widget, forms.CheckboxInput):
                continue
            css = field.widget.attrs.get("class", "")
            field.widget.attrs["class"] = f"{css} field".strip()


class SiteForm(StyledModelForm):
    class Meta:
        model = Site
        fields = ["name", "address"]


class EquipmentForm(StyledModelForm):
    class Meta:
        model = Equipment
        fields = ["site", "name", "code", "status", "template"]


class ChecklistTemplateForm(StyledModelForm):
    class Meta:
        model = ChecklistTemplate
        fields = ["name", "description"]


class ChecklistItemForm(StyledModelForm):
    class Meta:
        model = ChecklistItem
        fields = ["template", "text", "is_critical"]
        labels = {"is_critical": "Failing this item is critical"}

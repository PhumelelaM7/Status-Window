from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.models import User

from .models import Profile


class SignUpForm(UserCreationForm):
    """
    Signup form based on Django's built-in UserCreationForm.

    UserCreationForm already handles username + password + a
    confirm-password field, including validation (matching
    passwords, password strength rules). We add email as an extra
    field on top of what it provides by default.
    """

    email = forms.EmailField(required=True)

    class Meta:
        model = User
        fields = ["username", "email", "password1", "password2"]


WEEKDAY_CHOICES = (
    ("0", "Monday"),
    ("1", "Tuesday"),
    ("2", "Wednesday"),
    ("3", "Thursday"),
    ("4", "Friday"),
    ("5", "Saturday"),
    ("6", "Sunday"),
)


class RestDaysForm(forms.Form):
    """Multi-select of weekly rest days on the Status page."""

    rest_days = forms.MultipleChoiceField(
        choices=WEEKDAY_CHOICES,
        required=False,
        widget=forms.CheckboxSelectMultiple,
        label="Weekly rest days",
    )

    def cleaned_rest_days(self):
        """Return selected weekdays as sorted ints."""

        return sorted(int(value) for value in self.cleaned_data.get("rest_days") or [])


class DisplayNameForm(forms.ModelForm):
    """Edit only the friendly name on the current user's Profile.

    Username stays the login name. Display name is what the app
    shows when it is set.
    """

    class Meta:
        from .models import Profile

        model = Profile
        fields = ["display_name"]
        labels = {"display_name": "Display name"}
        widgets = {
            "display_name": forms.TextInput(
                attrs={"placeholder": "Display name"}
            ),
        }
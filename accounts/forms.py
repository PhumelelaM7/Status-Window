from django import forms
from django.contrib.auth.forms import AuthenticationForm, UserCreationForm
from django.contrib.auth.models import User

from .emails import email_is_taken, normalize_email
from .models import Profile


class HunterLoginForm(AuthenticationForm):
    """Login form that accepts a hunter name or an email address."""

    username = forms.CharField(
        label="Username or email",
        widget=forms.TextInput(attrs={"autofocus": True, "autocomplete": "username"}),
    )


class SignUpForm(UserCreationForm):
    """
    Signup form based on Django's built-in UserCreationForm.

    UserCreationForm already handles username + password + a
    confirm-password field, including validation (matching
    passwords, password strength rules). We add email as an extra
    field on top of what it provides by default.
    """

    email = forms.EmailField(required=True)
    consent = forms.BooleanField(
        required=True,
        label=(
            "I agree to the Terms and Privacy Policy and consent to "
            "processing of my health-related workout data"
        ),
        error_messages={
            "required": (
                "Tick the box to agree to the Terms and Privacy Policy "
                "and to consent to processing of health-related workout data."
            ),
        },
    )

    class Meta:
        model = User
        fields = ["username", "email", "password1", "password2"]

    def clean_email(self):
        """Require a unique email, ignoring case."""

        email = normalize_email(self.cleaned_data.get("email"))
        if email_is_taken(email):
            raise forms.ValidationError("That email is already used by another account.")
        return email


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


class AccountEmailForm(forms.Form):
    """Change the login email. Uniqueness ignores case."""

    email = forms.EmailField(required=True, label="Email")

    def __init__(self, user, *args, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)
        if not self.is_bound:
            self.fields["email"].initial = user.email

    def clean_email(self):
        """Reject an email another account already holds."""

        email = normalize_email(self.cleaned_data.get("email"))
        if email_is_taken(email, exclude_pk=self.user.pk):
            raise forms.ValidationError("That email is already used by another account.")
        return email


class DeleteAccountForm(forms.Form):
    """Password re-entry plus a typed confirmation before deletion."""

    password = forms.CharField(
        label="Password",
        widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}),
    )
    confirm = forms.CharField(
        label="Type DELETE to confirm",
        widget=forms.TextInput(attrs={"autocomplete": "off"}),
    )

    def __init__(self, user, *args, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def clean_password(self):
        """Require the current account password."""

        password = self.cleaned_data.get("password") or ""
        if not self.user.check_password(password):
            raise forms.ValidationError("That password is not correct.")
        return password

    def clean_confirm(self):
        """Require the hunter to type DELETE."""

        typed = (self.cleaned_data.get("confirm") or "").strip()
        if typed != "DELETE":
            raise forms.ValidationError("Type DELETE in capital letters to confirm.")
        return typed

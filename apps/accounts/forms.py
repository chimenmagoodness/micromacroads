from django import forms
from django.contrib.auth.forms import UserCreationForm, AuthenticationForm
from .models import User

class SignupForm(UserCreationForm):
    role = forms.ChoiceField(choices=[(User.Role.CREATOR, "Creator"), (User.Role.BRAND, "Brand")])
    class Meta:
        model = User
        fields = ("email", "username", "role")
    def save(self, commit=True):
        user = super().save(commit=False)
        user.role = self.cleaned_data["role"]
        if commit: user.save()
        return user

class LoginForm(AuthenticationForm):
    username = forms.EmailField(label="Email address", widget=forms.EmailInput(attrs={"autocomplete":"email"}))

class ProfileSetupForm(forms.Form):
    name = forms.CharField(max_length=160, label="Your display name")

import re
from django import forms
from django.contrib.auth.models import User
from django.contrib.auth.forms import UserCreationForm
from django.core.exceptions import ValidationError

class UserRegisterForm(UserCreationForm):
    full_name = forms.CharField(
        max_length=150,
        required=False,
        label="Full Name",
        widget=forms.TextInput(attrs={
            'placeholder': 'Enter your full name',
            'autocomplete': 'name',
            'aria-label': 'Full Name',
        })
    )
    email = forms.EmailField(required=True)

    class Meta:
        model = User
        fields = ['full_name', 'username', 'email', 'password1', 'password2']

    def clean_full_name(self):
        return self.cleaned_data.get('full_name', '').strip()

    def clean_username(self):
        username = self.cleaned_data.get('username', '').strip()
        if not username:
            raise ValidationError("Username is required.")
        if len(username) < 3:
            raise ValidationError("Username must be at least 3 characters long.")
        if not re.match(r'^[a-zA-Z0-9_.]+$', username):
            raise ValidationError("Username can only contain letters, numbers, underscores, and periods.")
        if User.objects.filter(username__iexact=username).exists():
            raise ValidationError("Username is already taken, try a different one.")
        return username

    def clean_email(self):
        email = self.cleaned_data.get('email', '').strip().lower()
        if not email:
            raise ValidationError("Email address is required.")
        if User.objects.filter(email__iexact=email).exists():
            raise ValidationError("An account with this email address already exists. Please sign in or use a different email.")
        return email

    def clean(self):
        cleaned_data = super().clean()
        full_name = self.cleaned_data.get('full_name', '').strip()
        if full_name:
            parts = full_name.split(' ', 1)
            self.instance.first_name = parts[0]
            self.instance.last_name = parts[1] if len(parts) > 1 else ''
        email = self.cleaned_data.get('email', '').strip().lower()
        if email:
            self.instance.email = email
        return cleaned_data

    def clean_password1(self):
        password = self.cleaned_data.get('password1')
        username = self.cleaned_data.get('username')
        full_name = self.cleaned_data.get('full_name', '').strip()
        email = self.cleaned_data.get('email', '').strip().lower()
        if password:
            if len(password) < 8:
                raise ValidationError("Password must contain at least 8 characters.")
            if not re.search(r'[A-Z]', password):
                raise ValidationError("Password must contain at least one uppercase letter (A-Z).")
            if not re.search(r'[a-z]', password):
                raise ValidationError("Password must contain at least one lowercase letter (a-z).")
            if not re.search(r'[0-9]', password):
                raise ValidationError("Password must contain at least one number (0-9).")
            if not re.search(r'[!@#$%^&*(),.?":{}|<>_\-+=~`[\]\\/]', password):
                raise ValidationError("Password must contain at least one special symbol (!@#$%^&*).")
            if username or full_name or email:
                from django.contrib.auth.password_validation import UserAttributeSimilarityValidator
                validator = UserAttributeSimilarityValidator()
                parts = full_name.split(' ', 1) if full_name else ['', '']
                test_user = User(
                    username=username or '',
                    first_name=parts[0],
                    last_name=parts[1] if len(parts) > 1 else '',
                    email=email or ''
                )
                validator.validate(password, user=test_user)
        return password

    def validate_password_for_user(self, user, password_field_name="password1"):
        password = self.cleaned_data.get("password1")
        if password:
            try:
                from django.contrib.auth.password_validation import validate_password
                validate_password(password, user)
            except ValidationError as error:
                self.add_error("password1", error)

    def save(self, commit=True):
        user = super().save(commit=False)
        full_name = self.cleaned_data.get('full_name', '').strip()
        if full_name:
            parts = full_name.split(' ', 1)
            user.first_name = parts[0]
            user.last_name = parts[1] if len(parts) > 1 else ''
        if commit:
            user.save()
        return user

class UserUpdateForm(forms.ModelForm):
    email = forms.EmailField(required=True)

    class Meta:
        model = User
        fields = ['username', 'email']

    def clean_username(self):
        username = self.cleaned_data.get('username', '').strip()
        if not username:
            raise ValidationError("Username is required.")
        if len(username) < 3:
            raise ValidationError("Username must be at least 3 characters long.")
        if not re.match(r'^[a-zA-Z0-9_.]+$', username):
            raise ValidationError("Username can only contain letters, numbers, underscores, and periods.")
        if User.objects.filter(username__iexact=username).exclude(pk=self.instance.pk).exists():
            raise ValidationError("Username is already taken, try a different one.")
        return username

    def clean_email(self):
        email = self.cleaned_data.get('email', '').strip().lower()
        if not email:
            raise ValidationError("Email address is required.")
        if User.objects.filter(email__iexact=email).exclude(pk=self.instance.pk).exists():
            raise ValidationError("An account with this email address already exists. Please use a different email.")
        return email

class ProfileUpdateForm(forms.ModelForm):
    class Meta:
        model = User  # If adding more profile fields, change to a Profile model
        fields = ['password']  # User can reset password

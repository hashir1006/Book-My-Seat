from django.contrib import messages
from django.contrib.auth.forms import AuthenticationForm, PasswordChangeForm
from .forms import UserRegisterForm, UserUpdateForm
from django.shortcuts import render, redirect
from django.contrib.auth import login, authenticate
from django.contrib.auth.decorators import login_required
from django.utils.http import url_has_allowed_host_and_scheme
from movies.models import Movie, Booking

def home(request):
    movies = Movie.objects.filter(is_published=True).prefetch_related('genres', 'languages')
    if not movies.exists():
        movies = Movie.objects.all().prefetch_related('genres', 'languages')
    return render(request, 'home.html', {'movies': movies})

def register(request):
    if request.user.is_authenticated:
        return redirect('/')

    if request.method == 'POST':
        form = UserRegisterForm(request.POST)
        if form.is_valid():
            form.save()
            username = form.cleaned_data.get('username')
            password = form.cleaned_data.get('password1')
            user = authenticate(username=username, password=password)
            login(request, user)
            return redirect('profile')
    else:
        form = UserRegisterForm()

    # Enhance input widgets with styling attributes and accessibility labels
    if 'username' in form.fields:
        form.fields['username'].widget.attrs.update({
            'class': 'form-control bms-input-control',
            'placeholder': 'Choose a username',
            'autocomplete': 'username',
            'aria-label': 'Username',
        })
    if 'email' in form.fields:
        form.fields['email'].widget.attrs.update({
            'class': 'form-control bms-input-control',
            'placeholder': 'name@example.com',
            'autocomplete': 'email',
            'aria-label': 'Email address',
        })
    if 'password1' in form.fields:
        form.fields['password1'].widget.attrs.update({
            'class': 'form-control bms-input-control',
            'placeholder': 'Create password (min 8 chars)',
            'autocomplete': 'new-password',
            'aria-label': 'Password',
        })
    if 'password2' in form.fields:
        form.fields['password2'].widget.attrs.update({
            'class': 'form-control bms-input-control',
            'placeholder': 'Re-enter your password',
            'autocomplete': 'new-password',
            'aria-label': 'Confirm password',
        })

    return render(request, 'users/register.html', {'form': form})

def login_view(request):
    if request.user.is_authenticated:
        return redirect('/')

    if request.method == 'POST':
        form = AuthenticationForm(request, data=request.POST)
        if form.is_valid():
            user = form.get_user()
            login(request, user)
            next_url = request.POST.get('next') or request.GET.get('next')
            if next_url and url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}):
                return redirect(next_url)
            return redirect('/')
    else:
        form = AuthenticationForm()

    # Enhance input widgets with styling attributes and accessibility labels
    form.fields['username'].widget.attrs.update({
        'class': 'form-control bms-input-control',
        'placeholder': 'Enter your username',
        'autocomplete': 'username',
        'aria-label': 'Username',
        'required': 'required',
    })
    form.fields['password'].widget.attrs.update({
        'class': 'form-control bms-input-control',
        'placeholder': 'Enter your password',
        'autocomplete': 'current-password',
        'aria-label': 'Password',
        'required': 'required',
    })

    return render(request, 'users/login.html', {'form': form})

@login_required
def profile(request):
    bookings = Booking.objects.filter(user=request.user).select_related('movie', 'theater', 'seat', 'payment').order_by('-booked_at')
    if request.method == 'POST':
        u_form = UserUpdateForm(request.POST, instance=request.user)
        if u_form.is_valid():
            u_form.save()
            messages.success(request, 'Your profile has been updated successfully.')
            return redirect('profile')
    else:
        u_form = UserUpdateForm(instance=request.user)

    if 'username' in u_form.fields:
        u_form.fields['username'].widget.attrs.update({
            'class': 'bms-card-input',
            'id': 'bms_input_username',
            'placeholder': 'Enter username',
            'autocomplete': 'username',
        })
    if 'email' in u_form.fields:
        u_form.fields['email'].widget.attrs.update({
            'class': 'bms-card-input',
            'id': 'bms_input_email',
            'placeholder': 'Enter email address',
            'autocomplete': 'email',
        })

    return render(request, 'users/profile.html', {'u_form': u_form, 'bookings': bookings})

@login_required
def reset_password(request):
    if request.method == 'POST':
        form=PasswordChangeForm(user=request.user,data=request.POST)
        if form.is_valid():
            form.save()
            return redirect('login')
    else:
        form=PasswordChangeForm(user=request.user)
    return render(request,'users/reset_password.html',{'form':form})
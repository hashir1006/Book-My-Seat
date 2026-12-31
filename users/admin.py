import secrets
import string
from django.contrib import admin, messages
from django.contrib.auth import get_user_model
from django.contrib.auth.admin import UserAdmin
from django.contrib.auth.models import Group, Permission
from django.db.models import Q
from django.http import HttpResponseRedirect
from django.template.response import TemplateResponse
from django.urls import reverse
from django.utils.html import format_html
from django.utils.safestring import mark_safe

from .models import UserProfile, OtpDeliveryLog

User = get_user_model()

# Safely unregister default User registration
try:
    admin.site.unregister(User)
except admin.sites.NotRegistered:
    pass


# ==============================================================================
# SITE BRANDING & PERMISSIONS
# ==============================================================================

admin.site.site_header = "BookMySeat Cinema Administration"
admin.site.site_title = "BookMySeat Admin Portal"
admin.site.index_title = "Cinema Command & System Administration"


from django.views.decorators.csrf import csrf_exempt


@csrf_exempt
def custom_admin_logout(request, extra_context=None):
    from django.contrib.auth import logout as auth_logout
    auth_logout(request)
    return HttpResponseRedirect(reverse('logout'))


admin.site.logout = custom_admin_logout


def admin_site_has_permission(request):
    """
    Access to Django Administration (/admin/) is reserved for Superusers
    and members of the SUPER_ADMIN group.
    Standard operational roles (Cinema Manager, Movie Manager, Content Moderator, View-Only Staff)
    and 'Admin Panel only' accounts operate exclusively within the Cinema Command Admin Panel (/admin-panel/).
    """
    return bool(
        request.user
        and request.user.is_authenticated
        and request.user.is_active
        and (
            request.user.is_superuser
            or request.user.groups.filter(name='SUPER_ADMIN').exists()
        )
    )


admin.site.has_permission = admin_site_has_permission


def generate_12char_verification_code():
    """Generates an unambiguous 12-character alphanumeric verification string."""
    chars = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
    return "".join(secrets.choice(chars) for _ in range(12))


def sync_role_groups():
    """
    Ensures the 5 standard operational role groups exist and have their exact
    permissions populated from the auth, movies, and users permission catalog.
    """
    try:
        roles = {
            'SUPER_ADMIN': Permission.objects.filter(
                content_type__app_label__in=['movies', 'users', 'auth']
            ),
            'CINEMA_MANAGER': Permission.objects.filter(
                Q(content_type__app_label='movies', content_type__model__in=['theater', 'screen', 'seat', 'showschedule', 'showseat', 'venue']) |
                Q(content_type__app_label='movies', codename__in=['view_booking', 'view_seatreservation', 'view_movie'])
            ),
            'MOVIE_MANAGER': Permission.objects.filter(
                Q(content_type__app_label='movies', content_type__model__in=['movie', 'genre', 'language', 'castmember', 'movieposter', 'carouselconfig']) |
                Q(content_type__app_label='movies', codename__in=['view_theater', 'view_showschedule'])
            ),
            'CONTENT_MODERATOR': Permission.objects.filter(
                Q(content_type__app_label='movies', content_type__model__in=['review', 'reviewreport']) |
                Q(content_type__app_label='movies', codename='view_movie') |
                Q(content_type__app_label='auth', codename='view_user') |
                Q(content_type__app_label='users', codename='view_userprofile')
            ),
            'VIEW_ONLY_STAFF': Permission.objects.filter(
                content_type__app_label__in=['movies', 'users', 'auth'],
                codename__startswith='view_'
            )
        }

        for name, perm_qs in roles.items():
            g, _ = Group.objects.get_or_create(name=name)
            g.permissions.set(list(perm_qs))
    except Exception:
        # Avoid blocking initial migrations / startup before DB tables exist
        pass


# Ensure role groups can be synced lazily or via signal/action without top-level query warnings
@admin.action(description="Sync standard role groups with security permissions")
def sync_role_groups_action(modeladmin, request, queryset):
    sync_role_groups()
    modeladmin.message_user(request, "Successfully synchronized standard role groups and security permissions.")


try:
    admin.site.unregister(Group)
except admin.sites.NotRegistered:
    pass


@admin.register(Group)
class RoleGroupAdmin(admin.ModelAdmin):
    list_display = ['name', 'permission_count', 'user_count']
    search_fields = ['name']
    filter_horizontal = ['permissions']
    actions = [sync_role_groups_action]

    def permission_count(self, obj):
        return obj.permissions.count()
    permission_count.short_description = "Permissions Granted"

    def user_count(self, obj):
        return obj.user_set.count()
    user_count.short_description = "Assigned Members"


# ==============================================================================
# USER PROFILE INLINE
# ==============================================================================

class UserProfileInline(admin.StackedInline):
    model = UserProfile
    can_delete = False
    verbose_name_plural = "Patron Profile & Security Details"
    fields = (
        ('avatar', 'phone'),
        'bio',
        ('is_email_verified', 'email_otp_attempts'),
        ('email_otp_created_at', 'email_otp_cooldown_until'),
        ('notify_bookings', 'notify_reminders', 'notify_offers')
    )
    readonly_fields = ('email_otp_created_at', 'email_otp_cooldown_until')


# ==============================================================================
# CUSTOM USER ADMIN
# ==============================================================================

@admin.register(User)
class CustomUserAdmin(UserAdmin):
    list_display = ('username', 'email', 'first_name', 'last_name', 'staff_status_role')
    inlines = [UserProfileInline]
    actions = [
        'delete_selected',
        'make_admin_action',
        'make_superadmin_action',
        'assign_cinema_manager_action',
        'assign_movie_manager_action',
        'assign_content_moderator_action',
        'assign_view_only_staff_action',
        'demote_to_regular_user_action',
    ]

    ROLE_LABELS = {
        'SUPER_ADMIN': ('Super Admin', '#fbbf24', 'rgba(245, 158, 11, 0.16)', 'rgba(245, 158, 11, 0.4)'),
        'CINEMA_MANAGER': ('Cinema Manager', '#38bdf8', 'rgba(14, 165, 233, 0.16)', 'rgba(14, 165, 233, 0.4)'),
        'MOVIE_MANAGER': ('Movie Manager', '#34d399', 'rgba(16, 185, 129, 0.16)', 'rgba(16, 185, 129, 0.4)'),
        'CONTENT_MODERATOR': ('Content Moderator', '#f472b6', 'rgba(236, 72, 153, 0.16)', 'rgba(236, 72, 153, 0.4)'),
        'VIEW_ONLY_STAFF': ('View-Only Staff', '#cbd5e1', 'rgba(148, 163, 184, 0.16)', 'rgba(148, 163, 184, 0.35)'),
    }

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related('groups')

    @admin.display(description='Staff status', ordering='is_staff')
    def staff_status_role(self, obj):
        if obj.is_superuser:
            label, fg, bg, bd = self.ROLE_LABELS['SUPER_ADMIN']
            return format_html(
                '<span style="display:inline-block;padding:2px 8px;border-radius:999px;font-size:11px;font-weight:600;color:{};background:{};border:1px solid {};white-space:nowrap;">{}</span>',
                fg, bg, bd, label
            )
        if obj.is_staff:
            groups = [g.name for g in obj.groups.all()]
            if groups:
                badges = []
                for gname in groups:
                    label, fg, bg, bd = self.ROLE_LABELS.get(
                        gname,
                        (gname.replace('_', ' ').title(), '#93c5fd', 'rgba(59, 130, 246, 0.16)', 'rgba(59, 130, 246, 0.4)')
                    )
                    badges.append(
                        format_html(
                            '<span style="display:inline-block;padding:2px 8px;border-radius:999px;font-size:11px;font-weight:600;color:{};background:{};border:1px solid {};white-space:nowrap;margin-right:4px;">{}</span>',
                            fg, bg, bd, label
                        )
                    )
                return mark_safe(''.join(str(b) for b in badges))
            return format_html(
                '<span style="display:inline-block;padding:2px 8px;border-radius:999px;font-size:11px;font-weight:600;color:#4ade80;background:rgba(34,197,94,0.14);border:1px solid rgba(34,197,94,0.38);white-space:nowrap;">{}</span>',
                'Admin (Staff)'
            )
        return format_html(
            '<span style="display:inline-block;padding:2px 8px;border-radius:999px;font-size:11px;font-weight:500;color:#94a3b8;background:rgba(148,163,184,0.08);border:1px solid rgba(148,163,184,0.22);white-space:nowrap;">{}</span>',
            'Customer'
        )

    @admin.action(description="Make selected users admin (Admin Panel only)")
    def make_admin_action(self, request, queryset):
        """
        Grants Admin status:
        - is_staff = True, is_superuser = False, is_active = True
        - Can log in and access the Cinema Command Admin Panel (/admin-panel/)
        - Cannot access Django administration site (/admin/)
        """
        movie_perms = Permission.objects.filter(content_type__app_label='movies')
        count = 0
        for u in queryset:
            u.is_staff = True
            u.is_superuser = False
            u.is_active = True
            u.save(update_fields=['is_staff', 'is_superuser', 'is_active'])
            u.user_permissions.add(*movie_perms)
            count += 1

        self.message_user(
            request,
            f"Successfully made {count} user(s) Admin. They can now log in and access the Cinema Command Admin Panel (/admin-panel/).",
            level=messages.SUCCESS
        )

    @admin.action(description="Make selected users superadmin (Admin Panel & Django Admin)")
    def make_superadmin_action(self, request, queryset):
        """
        Grants Superadmin status:
        - is_staff = True, is_superuser = True, is_active = True
        - Access to both the Cinema Command Admin Panel (/admin-panel/) and Django administration (/admin/)
        """
        super_group, _ = Group.objects.get_or_create(name='SUPER_ADMIN')
        count = 0
        for u in queryset:
            u.is_staff = True
            u.is_superuser = True
            u.is_active = True
            u.save(update_fields=['is_staff', 'is_superuser', 'is_active'])
            u.groups.add(super_group)
            count += 1

        self.message_user(
            request,
            f"Successfully made {count} user(s) Superadmin. They now have access to both the Admin Panel and Django Administration.",
            level=messages.SUCCESS
        )

    @admin.action(description="Assign role: Cinema Manager (Theaters, Screens, Shows, Seats)")
    def assign_cinema_manager_action(self, request, queryset):
        group, _ = Group.objects.get_or_create(name='CINEMA_MANAGER')
        count = 0
        for u in queryset:
            u.is_staff = True
            u.is_active = True
            u.save(update_fields=['is_staff', 'is_active'])
            u.groups.add(group)
            count += 1
        self.message_user(
            request,
            f"Successfully assigned Cinema Manager role to {count} user(s).",
            level=messages.SUCCESS
        )

    @admin.action(description="Assign role: Movie Manager (Movies, Cast, Posters, Carousel)")
    def assign_movie_manager_action(self, request, queryset):
        group, _ = Group.objects.get_or_create(name='MOVIE_MANAGER')
        count = 0
        for u in queryset:
            u.is_staff = True
            u.is_active = True
            u.save(update_fields=['is_staff', 'is_active'])
            u.groups.add(group)
            count += 1
        self.message_user(
            request,
            f"Successfully assigned Movie Manager role to {count} user(s).",
            level=messages.SUCCESS
        )

    @admin.action(description="Assign role: Content Moderator (Reviews & Reports)")
    def assign_content_moderator_action(self, request, queryset):
        group, _ = Group.objects.get_or_create(name='CONTENT_MODERATOR')
        count = 0
        for u in queryset:
            u.is_staff = True
            u.is_active = True
            u.save(update_fields=['is_staff', 'is_active'])
            u.groups.add(group)
            count += 1
        self.message_user(
            request,
            f"Successfully assigned Content Moderator role to {count} user(s).",
            level=messages.SUCCESS
        )

    @admin.action(description="Assign role: View-Only Staff (Audit & Monitoring)")
    def assign_view_only_staff_action(self, request, queryset):
        group, _ = Group.objects.get_or_create(name='VIEW_ONLY_STAFF')
        count = 0
        for u in queryset:
            u.is_staff = True
            u.is_active = True
            u.save(update_fields=['is_staff', 'is_active'])
            u.groups.add(group)
            count += 1
        self.message_user(
            request,
            f"Successfully assigned View-Only Staff role to {count} user(s).",
            level=messages.SUCCESS
        )

    @admin.action(description="Demote selected users to regular user")
    def demote_to_regular_user_action(self, request, queryset):
        """
        Revokes administrative access:
        - is_staff = False, is_superuser = False
        - Removes from all role groups
        """
        role_groups = Group.objects.filter(name__in=[
            'SUPER_ADMIN', 'CINEMA_MANAGER', 'MOVIE_MANAGER', 'CONTENT_MODERATOR', 'VIEW_ONLY_STAFF'
        ])
        count = 0
        for u in queryset:
            if u == request.user:
                self.message_user(
                    request,
                    "Safety check: You cannot demote your own currently logged-in account.",
                    level=messages.WARNING
                )
                continue
            u.is_staff = False
            u.is_superuser = False
            u.save(update_fields=['is_staff', 'is_superuser'])
            u.groups.remove(*role_groups)
            u.user_permissions.clear()
            count += 1

        if count:
            self.message_user(
                request,
                f"Successfully demoted {count} user(s) to Regular User.",
                level=messages.SUCCESS
            )

    @admin.action(description="Delete selected users")
    def delete_selected(self, request, queryset):
        """
        Human-verified deletion action for selected users.
        Requires the user to type a randomly generated 12-character verification string before deletion executes.
        """
        # Safety check: prevent deleting current user
        if request.user in queryset:
            self.message_user(
                request,
                "Safety check: You cannot delete your own currently logged-in account.",
                level=messages.ERROR
            )
            return HttpResponseRedirect(request.get_full_path())

        if request.POST.get('post') == 'yes':
            expected_code = request.session.get('user_delete_verification_code', '').strip().upper()
            submitted_code = (request.POST.get('verification_input') or '').strip().upper()

            if not expected_code or submitted_code != expected_code:
                self.message_user(
                    request,
                    "Human verification failed: The 12-character verification code did not match. User deletion cancelled.",
                    level=messages.ERROR
                )
                return HttpResponseRedirect(request.get_full_path())

            # Verified! Clear verification code and delegate deletion to Django's delete_selected
            request.session.pop('user_delete_verification_code', None)
            return admin.actions.delete_selected(self, request, queryset)

        # Generate fresh 12-character verification code
        code = generate_12char_verification_code()
        request.session['user_delete_verification_code'] = code

        # Delegate to Django's delete_selected to build the full object dependency tree
        response = admin.actions.delete_selected(self, request, queryset)
        if isinstance(response, TemplateResponse):
            response.template_name = 'admin/auth/user/delete_selected_confirmation.html'
            response.context_data['verification_code'] = code

        return response

    def delete_view(self, request, object_id, extra_context=None):
        """
        Enforce the 12-character human verification step when deleting a single user from their change page.
        """
        target_user = self.get_object(request, object_id)
        if target_user and target_user == request.user:
            self.message_user(
                request,
                "Safety check: You cannot delete your own currently logged-in account.",
                level=messages.ERROR
            )
            return HttpResponseRedirect(reverse('admin:auth_user_change', args=[object_id]))

        if request.method == 'POST':
            expected_code = request.session.get('user_delete_verification_code', '').strip().upper()
            submitted_code = (request.POST.get('verification_input') or '').strip().upper()

            if not expected_code or submitted_code != expected_code:
                self.message_user(
                    request,
                    "Human verification failed: The 12-character verification code did not match. User deletion cancelled.",
                    level=messages.ERROR
                )
                return HttpResponseRedirect(reverse('admin:auth_user_change', args=[object_id]))

            request.session.pop('user_delete_verification_code', None)

        code = generate_12char_verification_code()
        request.session['user_delete_verification_code'] = code
        extra_context = extra_context or {}
        extra_context['verification_code'] = code
        return super().delete_view(request, object_id, extra_context=extra_context)


# ==============================================================================
# USER PROFILE & OTP DELIVERY ADMIN
# ==============================================================================

@admin.register(UserProfile)
class UserProfileAdmin(admin.ModelAdmin):
    list_display = [
        'avatar_icon', 'user', 'user_email', 'phone',
        'email_verified_badge', 'email_otp_attempts', 'completion_score', 'created_at'
    ]
    list_filter = ['is_email_verified', 'created_at']
    search_fields = ['user__username', 'user__email', 'phone', 'bio']
    readonly_fields = ['created_at', 'updated_at', 'email_otp_created_at', 'email_otp_cooldown_until']
    actions = ['verify_emails_action', 'reset_otp_cooldown_action', 'revoke_email_verification_action']

    def user_email(self, obj):
        return obj.user.email or "-"
    user_email.short_description = "Email"

    def avatar_icon(self, obj):
        return format_html('<i class="{}" style="font-size: 1.25rem; color: #38BDF8;"></i>', obj.avatar or 'fas fa-user')
    avatar_icon.short_description = "Avatar"

    def email_verified_badge(self, obj):
        if obj.is_email_verified:
            return mark_safe('<span class="bms-badge bms-badge-success">✓ Verified</span>')
        return mark_safe('<span class="bms-badge bms-badge-danger">✗ Unverified</span>')
    email_verified_badge.short_description = "Email Status"

    def completion_score(self, obj):
        pct = obj.completion_percentage
        color = "#10B981" if pct >= 80 else ("#F59E0B" if pct >= 50 else "#EF4444")
        return format_html('<span style="font-weight: 700; color: {};">{}%</span>', color, pct)
    completion_score.short_description = "Profile Score"

    @admin.action(description="Mark selected profiles as email verified")
    def verify_emails_action(self, request, queryset):
        count = 0
        for profile in queryset:
            profile.mark_email_verified()
            count += 1
        self.message_user(request, f"Successfully verified email for {count} profile(s).", level=messages.SUCCESS)

    @admin.action(description="Reset OTP cooldown & unlock failed attempts")
    def reset_otp_cooldown_action(self, request, queryset):
        queryset.update(email_otp_attempts=0, email_otp_cooldown_until=None)
        self.message_user(request, f"Reset OTP attempts and cooldown for {queryset.count()} profile(s).", level=messages.SUCCESS)

    @admin.action(description="Revoke email verification status")
    def revoke_email_verification_action(self, request, queryset):
        queryset.update(is_email_verified=False)
        self.message_user(request, f"Revoked email verification for {queryset.count()} profile(s).", level=messages.WARNING)


@admin.register(OtpDeliveryLog)
class OtpDeliveryLogAdmin(admin.ModelAdmin):
    list_display = ['recipient_email', 'user', 'status_badge', 'attempts', 'created_at', 'sent_at']
    list_filter = ['status', 'created_at']
    search_fields = ['recipient_email', 'user__username', 'error_message']
    readonly_fields = ['user', 'recipient_email', 'status', 'error_message', 'attempts', 'created_at', 'sent_at']
    actions = ['mark_as_sent_action']

    def status_badge(self, obj):
        if obj.status == OtpDeliveryLog.STATUS_SENT:
            return mark_safe('<span class="bms-badge bms-badge-success">Sent (Brevo)</span>')
        elif obj.status == OtpDeliveryLog.STATUS_PENDING:
            return mark_safe('<span class="bms-badge bms-badge-warning">Pending</span>')
        return mark_safe('<span class="bms-badge bms-badge-danger">Failed</span>')
    status_badge.short_description = "Status"

    @admin.action(description="Mark selected OTP delivery logs as Sent")
    def mark_as_sent_action(self, request, queryset):
        from django.utils import timezone
        queryset.update(status=OtpDeliveryLog.STATUS_SENT, sent_at=timezone.now(), error_message=None)
        self.message_user(request, f"Updated {queryset.count()} OTP log(s) to Sent.", level=messages.SUCCESS)

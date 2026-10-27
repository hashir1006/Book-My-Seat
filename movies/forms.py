from django import forms
from .models import Review, ReviewReport


class ReviewForm(forms.ModelForm):
    rating = forms.ChoiceField(
        choices=[(1, '1 — Poor'), (2, '2 — Fair'), (3, '3 — Good'), (4, '4 — Very Good'), (5, '5 — Excellent')],
        widget=forms.Select(attrs={'class': 'form-select rating-select'})
    )
    title = forms.CharField(
        max_length=150,
        required=False,
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Short headline for your review (optional)'})
    )
    content = forms.CharField(
        widget=forms.Textarea(attrs={'class': 'form-control', 'rows': 4, 'placeholder': 'Share what you enjoyed or disliked about the movie, acting, visuals, and direction...'})
    )

    class Meta:
        model = Review
        fields = ['rating', 'title', 'content']

    def clean_rating(self):
        val = int(self.cleaned_data['rating'])
        if val < 1 or val > 5:
            raise forms.ValidationError("Rating must be between 1 and 5 stars.")
        return val

    def clean_content(self):
        content = self.cleaned_data.get('content', '').strip()
        if len(content) < 5:
            raise forms.ValidationError("Review text must be at least 5 characters long.")
        if len(content) > 3000:
            raise forms.ValidationError("Review text cannot exceed 3,000 characters.")
        return content


class ReviewReportForm(forms.ModelForm):
    class Meta:
        model = ReviewReport
        fields = ['reason', 'details']
        widgets = {
            'reason': forms.Select(attrs={'class': 'form-select'}),
            'details': forms.Textarea(attrs={'class': 'form-control', 'rows': 3, 'placeholder': 'Optional details to help staff moderators...'})
        }

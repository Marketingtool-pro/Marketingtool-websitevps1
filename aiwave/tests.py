from django.test import TestCase
from django.urls import reverse

from wowdash_app.models import UserQueries


class ContactFormTests(TestCase):
    data = {
        'name': 'Test Visitor',
        'email': 'visitor@example.com',
        'subject': 'Question',
        'phone': '',
        'message': 'Hello',
    }

    def submit(self, **changes):
        return self.client.post(
            reverse('aiwave-help'), {**self.data, **changes}, secure=True, follow=True)

    def test_message_without_phone_is_saved(self):
        response = self.submit()
        self.assertEqual(UserQueries.objects.get().phone, '')
        self.assertContains(response, 'Your message has been sent.')

    def test_message_with_phone_is_saved(self):
        self.submit(phone='+1-202-555-0174')
        self.assertEqual(UserQueries.objects.get().phone, '+1-202-555-0174')

    def test_missing_message_shows_an_error(self):
        response = self.submit(message='')
        self.assertFalse(UserQueries.objects.exists())
        self.assertContains(response, 'Your message was not sent.')

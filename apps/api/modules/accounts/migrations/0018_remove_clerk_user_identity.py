from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("accounts", "0017_user_email_verified")]

    operations = [migrations.RemoveField(model_name="user", name="clerk_user_id")]

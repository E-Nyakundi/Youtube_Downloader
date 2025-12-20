# start_server.py
import sys

# Fix the import before anything else
try:
    import audioop
    # Create fake pyaudioop
    class FakeAudioop:
        pass
    
    fake_module = FakeAudioop()
    # Copy all functions from audioop
    for name in dir(audioop):
        if not name.startswith('_'):
            setattr(fake_module, name, getattr(audioop, name))
    
    fake_module.__name__ = 'pyaudioop'
    sys.modules['pyaudioop'] = fake_module
    
    print("✅ Fixed pyaudioop import")
except ImportError as e:
    print(f"❌ Error fixing pyaudioop: {e}")

# Now start Django
import os
import django
from django.core.management import execute_from_command_line

if __name__ == '__main__':
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'YTD.settings')
    django.setup()
    execute_from_command_line(['manage.py', 'runserver'])
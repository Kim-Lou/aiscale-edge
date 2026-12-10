"""Start each installed release in English; preserve manual choice within that release."""
from pathlib import Path


def load_english(preference, release_id):
    marker = preference.with_name('display-language-release')
    preference.parent.mkdir(parents=True, exist_ok=True)
    if not marker.is_file() or marker.read_text().strip() != release_id:
        preference.write_text('en')
        temporary = marker.with_suffix('.new')
        temporary.write_text(release_id + '\n')
        temporary.replace(marker)
    return not preference.is_file() or preference.read_text().strip() != 'zh'

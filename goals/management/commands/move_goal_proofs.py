"""Move existing goal proof files into PRIVATE_MEDIA_ROOT.

Safe to run more than once. Files already in the private directory
are left alone. Database paths stay as goal_proofs/<user_id>/<uuid>.
"""

import shutil
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

from goals.models import GoalCompletionReport


class Command(BaseCommand):
    """Copy or move proof files out of public MEDIA_ROOT."""

    help = (
        "Move goal proof images from MEDIA_ROOT to PRIVATE_MEDIA_ROOT. "
        "Idempotent: files already in the private directory are skipped."
    )

    def handle(self, *args, **options):
        private_root = Path(settings.PRIVATE_MEDIA_ROOT)
        media_root = Path(settings.MEDIA_ROOT)
        private_root.mkdir(parents=True, exist_ok=True)

        moved = 0
        skipped = 0
        missing = 0

        reports = GoalCompletionReport.objects.exclude(proof_image="").exclude(
            proof_image=None
        )
        for report in reports.iterator():
            name = (report.proof_image.name or "").replace("\\", "/").lstrip("/")
            if not name:
                continue
            dest = private_root / name
            src = media_root / name
            if dest.exists():
                skipped += 1
                if src.exists() and src.resolve() != dest.resolve():
                    src.unlink()
                continue
            if src.exists():
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(src), str(dest))
                moved += 1
                continue
            missing += 1
            self.stderr.write(f"Missing proof file for report {report.id}: {name}")

        self.stdout.write(
            f"Moved {moved} proof file(s), skipped {skipped} already private, "
            f"{missing} missing."
        )

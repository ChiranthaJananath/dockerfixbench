from app.services.specialists.base import SpecialistAgent


class DiskSpecialist(SpecialistAgent):
    category = "disk"
    namespace = "disk"
    category_guidance = """\
Focus signals:
  - "no space left on device", write failures
  - inode exhaustion
  - log rotation issues filling disk

Preferred actions:
  - `docker system prune -f` — stopped containers, unused networks, dangling
    images. Reclaims most of what a full disk is usually holding.
  - `docker image prune -f` for image bloat specifically.
  - Restart container ONLY if a per-container disk reset is required

NEVER recommend `docker system prune -f --volumes`. The volume flag is what
makes a prune unrecoverable: prune removes stopped containers FIRST, which
leaves their volumes unreferenced, and the same command then deletes those
volumes. A database container that happened to be stopped loses its data in
one step. The space it reclaims over a plain prune is rarely the space that
filled the disk, so the trade is bad in both directions."""

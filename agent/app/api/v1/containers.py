"""
Container management + watcher control.

Endpoints
  GET    /containers/                 list registered containers (+ live watch state)
  GET    /containers/_available       list containers actually running on the host
  POST   /containers/                 register a container
  DELETE /containers/{name}           unregister + stop watching
  POST   /containers/{name}/watch     start the watcher thread
  POST   /containers/{name}/unwatch   stop the watcher thread
  GET    /containers/_watchers/status raw watcher thread states
"""
from __future__ import annotations

from functools import lru_cache

import docker
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.container import Container
from app.schemas.container import ContainerCreate
from app.services.orchestrator import watcher_manager

router = APIRouter(prefix="/containers", tags=["containers"])
@lru_cache(maxsize=1)
def _client():
    """
    Docker client, built on first use.

    Deliberately lazy: a module-level `docker.from_env()` makes IMPORTING
    this module fail wherever the daemon is unreachable, which takes the
    whole application down with it -- the FastAPI app, the test suite and
    the evaluation harness, none of which need a daemon to be imported.
    Observed: with Docker Desktop stopped, `tests/test_api_auth.py` could
    not even be collected.

    Same pattern as allow_list, checks and protection.
    """
    import docker

    return docker.from_env()


def _serialize(row: Container, active: dict[str, bool]) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "enabled": row.enabled,
        "watching": bool(active.get(row.name, False)),
    }


@router.get("/")
def list_containers(db: Session = Depends(get_db)):
    active = watcher_manager.list_active()
    return [_serialize(r, active) for r in db.query(Container).all()]


@router.get("/_available")
def list_available():
    """Containers currently running on the host Docker daemon."""
    out = []
    try:
        for c in _client().containers.list(all=True):
            out.append({
                "name": c.name,
                "status": c.status,
                "image": (c.image.tags[0] if c.image.tags else c.short_id),
            })
    except Exception as e:
        raise HTTPException(500, f"Could not query Docker: {e}")
    return out


@router.post("/", status_code=201)
def add_container(payload: ContainerCreate, db: Session = Depends(get_db)):
    if db.query(Container).filter(Container.name == payload.name).first():
        raise HTTPException(400, "Container already registered")

    row = Container(name=payload.name, enabled=payload.enabled)
    db.add(row)
    db.commit()
    db.refresh(row)

    if row.enabled:
        watcher_manager.start(row.name)

    return _serialize(row, watcher_manager.list_active())


@router.delete("/{name}")
def delete_container(name: str, db: Session = Depends(get_db)):
    row = db.query(Container).filter(Container.name == name).first()
    if not row:
        raise HTTPException(404, "Container not registered")

    watcher_manager.stop(name)
    db.delete(row)
    db.commit()
    return {"message": f"Container '{name}' removed and watcher stopped."}


@router.post("/{name}/watch")
def start_watch(name: str, db: Session = Depends(get_db)):
    row = db.query(Container).filter(Container.name == name).first()
    if not row:
        raise HTTPException(404, "Container not registered")

    row.enabled = True
    db.commit()
    watcher_manager.start(name)
    return {"message": f"Watching '{name}'.", "watching": True}


@router.post("/{name}/unwatch")
def stop_watch(name: str, db: Session = Depends(get_db)):
    row = db.query(Container).filter(Container.name == name).first()
    if not row:
        raise HTTPException(404, "Container not registered")

    row.enabled = False
    db.commit()
    watcher_manager.stop(name)
    return {"message": f"Stopped watching '{name}'.", "watching": False}


@router.get("/_watchers/status")
def watcher_status():
    return watcher_manager.list_active()

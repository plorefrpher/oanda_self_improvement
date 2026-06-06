"""Strategy versioning — snapshot, rollback, and prune strategy code and params."""
import json
from pathlib import Path
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from db.models import Strategy, StrategyVersion

import structlog

log = structlog.get_logger("strategy_versioner")

DEFAULT_STRATEGY_DIR = Path(__file__).parent.parent / "strategies"


def bump_version(current: str, bump_type: str) -> str:
    """Bump a semver string. bump_type: major, minor, patch."""
    parts = [int(x) for x in current.split(".")]
    if bump_type == "major":
        return f"{parts[0] + 1}.0.0"
    elif bump_type == "minor":
        return f"{parts[0]}.{parts[1] + 1}.0"
    else:
        return f"{parts[0]}.{parts[1]}.{parts[2] + 1}"


def snapshot_version(
    session: Session,
    strategy_name: str,
    bump_type: str,
    change_description: str,
    strategy_dir: Path = DEFAULT_STRATEGY_DIR,
) -> str:
    """Snapshot current strategy code + params before a change. Returns new version."""
    strat = session.query(Strategy).filter_by(name=strategy_name).first()
    if not strat:
        raise ValueError(f"Strategy {strategy_name} not found")

    code_path = strategy_dir / f"{strategy_name}.py"
    code_snapshot = code_path.read_text() if code_path.exists() else None

    new_version = bump_version(strat.version or "1.0.0", bump_type)

    sv = StrategyVersion(
        strategy_name=strategy_name,
        version=new_version,
        code_snapshot=code_snapshot,
        parameters=strat.parameters,
        pair_parameters=strat.pair_parameters,
        fitness_score=strat.fitness_score,
        enhancement_stage=strat.enhancement_stage,
        enhancements_applied=strat.enhancements_applied,
        best_session=strat.best_session,
        best_overlay=strat.best_overlay,
        ml_model_path=strat.ml_model_path,
        change_description=change_description,
    )
    session.add(sv)

    strat.version = new_version
    strat.updated_at = datetime.now(timezone.utc)
    session.commit()

    log.info("version_snapshot", strategy=strategy_name, version=new_version,
             change=change_description)
    return new_version


def rollback_to_version(
    session: Session,
    strategy_name: str,
    version: str,
    strategy_dir: Path = DEFAULT_STRATEGY_DIR,
) -> bool:
    """Restore strategy code and params from a version snapshot."""
    sv = (session.query(StrategyVersion)
          .filter_by(strategy_name=strategy_name, version=version)
          .first())
    if not sv:
        log.warning("rollback_version_not_found", strategy=strategy_name, version=version)
        return False

    strat = session.query(Strategy).filter_by(name=strategy_name).first()
    if not strat:
        return False

    # Restore code file
    if sv.code_snapshot:
        code_path = strategy_dir / f"{strategy_name}.py"
        code_path.write_text(sv.code_snapshot)

    # Restore DB fields
    strat.parameters = sv.parameters
    strat.pair_parameters = sv.pair_parameters
    strat.best_session = sv.best_session
    strat.best_overlay = sv.best_overlay
    strat.ml_model_path = sv.ml_model_path
    strat.version = sv.version
    strat.updated_at = datetime.now(timezone.utc)
    session.commit()

    log.info("version_rollback", strategy=strategy_name, to_version=version)
    return True


def rollback_to_best(
    session: Session,
    strategy_name: str,
    strategy_dir: Path = DEFAULT_STRATEGY_DIR,
) -> bool:
    """Rollback to the version with the highest fitness score."""
    best = (session.query(StrategyVersion)
            .filter_by(strategy_name=strategy_name)
            .filter(StrategyVersion.fitness_score.isnot(None))
            .order_by(StrategyVersion.fitness_score.desc())
            .first())
    if not best:
        return False
    return rollback_to_version(session, strategy_name, best.version, strategy_dir)


def get_version_history(session: Session, strategy_name: str) -> list[dict]:
    """Return version timeline for a strategy."""
    versions = (session.query(StrategyVersion)
                .filter_by(strategy_name=strategy_name)
                .order_by(StrategyVersion.created_at.desc())
                .all())
    return [
        {
            "version": v.version,
            "fitness_score": v.fitness_score,
            "enhancement_stage": v.enhancement_stage,
            "change_description": v.change_description,
            "created_at": v.created_at.isoformat() if v.created_at else None,
        }
        for v in versions
    ]


def prune_versions(session: Session, strategy_name: str, keep: int = 10):
    """Delete oldest versions beyond the retention limit."""
    versions = (session.query(StrategyVersion)
                .filter_by(strategy_name=strategy_name)
                .order_by(StrategyVersion.created_at.desc())
                .all())
    if len(versions) > keep:
        for v in versions[keep:]:
            session.delete(v)
        session.commit()
        log.info("versions_pruned", strategy=strategy_name,
                 deleted=len(versions) - keep, kept=keep)

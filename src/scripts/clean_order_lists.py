"""
One-off cleanup (December 2026) for display values that leaked into the database.

Saving a procedure used to copy the sample associations' leftover pydantic values (the plate-map tooltip,
control_type, run, submission_rank) into their misc_info. raw_pydantic_dict merges misc_info, so the manager's order lists
offered those keys, and Submit saved them into the procedure types' sample lists, where they stayed. Older data also
left procedure fields (proceduretype, technician, ...) in those lists. PydBaseClass.stored_extras now stops the leak;
this removes what's already there:

    1. the leaked keys from ProcedureSampleAssociation and Sample misc_info;
    2. from each procedure type's and submission type's sample list, entries that nothing provides any more (not a
    Sample / sample association field, not in any row's misc_info, not computed by raw_pydantic_dict), e.g. the old
    procedure fields and tooltip. control_type, run and submission_rank stay: the associations compute them.

Report only unless --apply is given:
    python src/scripts/clean_order_lists.py            # what would change
    python src/scripts/clean_order_lists.py --apply    # change it
"""
import sys
from pathlib import Path

LEAKED = {"tooltip", "control_type", "run", "submission_rank"}
# NOTE: How many rows of each kind to read through raw_pydantic_dict to find computed keys (to_pydantic is slow).
COMPUTED_SAMPLE = 50


def clean_order_lists(ctx, apply: bool = False) -> None:
    """
    Args:
        ctx (Settings): All scripts must take ctx as an argument to maintain interoperability.
        apply (bool): Make the changes; otherwise only report them.
    """
    from backend.db.models import ProcedureSampleAssociation, ClientSubmissionSampleAssociation, Sample, ProcedureType, SubmissionType
    from backend.validators.pydant import PydSample, PydProcedureSampleAssociation, PydClientSubmissionSampleAssociation, is_backref_key
    session = ctx.database.session()
    verb = "cleaned" if apply else "would be cleaned"
    # 1. leaked keys in misc_info
    for model in (ProcedureSampleAssociation, Sample):
        rows = session.query(model).all()
        hits = [row for row in rows if LEAKED & set(row._misc_info or {})]
        print(f"{model.__name__}: {len(hits)} of {len(rows)} rows {verb} ({', '.join(sorted(LEAKED))})")
        if apply:
            for row in hits:
                # NOTE: A new dict, so the change is always seen as one (see flag_modified).
                row._misc_info = {key: value for key, value in dict(row._misc_info).items() if key not in LEAKED}
    def provided(models: tuple, pydantic_models: tuple) -> set:
        """
        Every name a sample list can still offer for these models: their fields, the misc_info keys stored on any row
        (less the leaked ones), and the keys raw_pydantic_dict computes (read from a sample of rows). control_type, run and
        submission_rank are computed for sample associations, so they stay; only their stored copies were leaked.
        """
        names = set()
        for model in pydantic_models:
            names |= set(model.model_fields)
        for model in models:
            for row in session.query(model).all():
                names |= set(row._misc_info or {}) - LEAKED
            for row in session.query(model).limit(COMPUTED_SAMPLE).all():
                names |= set(row.to_pydantic().raw_pydantic_dict)
        return names - {"tooltip"}

    def prune(owner, label: str, offered: set) -> None:
        items = list(owner._sample_exclude_order or [])
        keep = [item for item in items if item.get("name") in offered and not is_backref_key(item.get("name"))]
        gone = [item.get("name") for item in items if item not in keep]
        if gone:
            print(f"{label} {owner.name}: sample list entries {verb}: {', '.join(gone)}")
            if apply:
                owner._sample_exclude_order = [dict(item, index=ii) for ii, item in enumerate(keep)]

    # 2. procedure types' sample lists: entries nothing provides any more
    offered = provided((ProcedureSampleAssociation, Sample), (PydSample, PydProcedureSampleAssociation))
    for proceduretype in session.query(ProcedureType).all():
        prune(proceduretype, "ProcedureType", offered)
    # 3. submission types' sample lists, the same way
    offered = provided((ClientSubmissionSampleAssociation, Sample), (PydSample, PydClientSubmissionSampleAssociation))
    for submissiontype in session.query(SubmissionType).all():
        prune(submissiontype, "SubmissionType", offered)
    if apply:
        session.commit()
        print("Saved.")
    else:
        session.rollback()
        print("Nothing changed (report only). Run with --apply to make these changes.")


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "submissions"))
    from tools import ctx
    clean_order_lists(ctx, apply="--apply" in sys.argv)
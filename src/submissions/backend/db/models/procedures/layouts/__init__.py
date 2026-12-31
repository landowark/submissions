from __future__ import annotations
from logging import getLogger
logger = getLogger(f"submissions.{__name__}")
from tools import iterable_enforcer
from typing import Generator, TYPE_CHECKING
from datetime import datetime
if TYPE_CHECKING:
    from backend.validators.pydant import PydProcedureSampleAssociation, PydProcedure

class SampleLayout():

    def __init__(self, proceduretype, source) -> None:
        self.proceduretype = proceduretype
        self.source = source
        _derive_settings = self.proceduretype.derive_settings.get(self.__class__.__name__, {})
        self.settings = _derive_settings
        self.dummy_pyd = self.make_dummy_pyd()

    def sort_samples(self):
        from backend.db.models import Run, Procedure
        if isinstance(self.source, Run):
            return sorted(self.source.runsampleassociation, key=lambda s: s.run_rank)
        elif isinstance(self.source, Procedure):
            return sorted(self.source.proceduresampleassociation, key=lambda s: (s.column, s.row))
        else:
            raise TypeError(f"Unreadable data type: {self.source}")

    @staticmethod
    def rank_and_enable(sample, assoc, iii:int):
        sample.control_type = "positivecontrol" if sample.is_control == 1 else "negativecontrol" if sample.is_control == -1 else "sample"
        sample.procedure_rank = getattr(assoc, "run_rank", iii)
        sample.enabled = getattr(assoc, "enabled", True)
        return sample

    def make_dummy_pyd(self) -> PydProcedure:
        from backend.db.models import Run, Procedure
        from backend.validators.pydant import PydProcedure
        if isinstance(self.source, Run):
            run = self.source
        elif isinstance(self.source, Procedure):
            run = self.source.run
        return PydProcedure(
            proceduretype=self.proceduretype.to_pydantic(),
            run=run.to_pydantic() if run is not None else None,
            technician="NA",
            repeat=False,
            repeat_of=None,
            sample=[],
            reagentlot=[],
            equipment=[],
            results=[],
            started_date=run.started_date if run else datetime.now(),
            completed_date=None,
            sql_instance=Procedure(),
        )

    def output_pyd(self):
        self.dummy_pyd.sample = [item for item in self.samples()]
        self.dummy_pyd.active_reagentroles = [item.reagentrole.name for item in self.proceduretype.proceduretypereagentroleassociation if item.always_used]
        self.dummy_pyd.active_equipmentroles = [item.equipmentrole.name for item in self.proceduretype.proceduretypeequipmentroleassociation if item.always_used]
        self.dummy_pyd.used_tips = {}
        return self.dummy_pyd


class FromPrevious(SampleLayout):

    # def __init__(self, proceduretype, source) -> None:
    #     super().__init__(proceduretype, source)

    def samples(self, *args, **kwargs) -> Generator[PydProcedureSampleAssociation, None, None]:
        from backend.db.models import RunSampleAssociation, Procedure, Run, ProcedureSampleAssociation
        from backend.validators.pydant import PydProcedureSampleAssociation
        # if isinstance(self.source, Run):
            # Put run samples in to new procedure
        for iii, assoc in enumerate(self.sort_samples(), start=1):
            if isinstance(assoc, RunSampleAssociation):
                sample = assoc.to_PydProcedureSampleAssociation(procedure=Procedure())  # or a dummy PydProcedure
            elif isinstance(assoc, ProcedureSampleAssociation):
                sample = assoc.to_new_procedure(procedure=Procedure())
            else:
                raise TypeError(f"Unreadable association type: {assoc}") 
            if isinstance(sample, PydProcedureSampleAssociation):
                if sample.row < 1 or sample.column < 1:
                    row, column = self.proceduretype.ranked_plate.get(sample.procedure_rank or (iii, None), (iii, None))
                    sample.row = row
                    sample.column = column
                sample = self.rank_and_enable(sample, assoc, iii)
                yield sample
        # elif isinstance(self.source, Procedure):
        #     for iii, assoc in enumerate(self.sort_samples, start=1):
        #         assoc: ProcedureSampleAssociation
        #         sample = assoc.to_new_procedure(procedure=Procedure())
        #         if isinstance(sample, PydProcedureSampleAssociation):
        #             if sample.row < 1 or sample.column < 1:
        #                 row, column = self.proceduretype.ranked_plate.get(sample.procedure_rank or (iii, None), (iii, None))
        #                 sample.row = row
        #                 sample.column = column
        #             sample = self.rank_and_enable(sample, assoc, iii)
        #             yield sample

        

class ReplicateColumns(SampleLayout):

    def __init__(self, proceduretype, source) -> None:
        super().__init__(proceduretype, source)
        self.settings = iterable_enforcer(self.settings, pass_dict=False)

    @staticmethod
    def create_mapping(settings):
        source_start, source_end = settings["source"]
        dest_start, dest_end = settings["destination"]
        if source_start > source_end or dest_start > dest_end:
            raise ValueError("Column ranges must have start <= end")
        source_columns = list(range(source_start, source_end + 1))
        mapping = {}
        for i, dest_col in enumerate(range(dest_start, dest_end + 1)):
            source_col = source_columns[i % len(source_columns)]
            mapping[dest_col] = source_col
        return mapping

    def samples(self, *args, **kwargs) -> Generator[PydProcedureSampleAssociation, None, None]:
        from backend.db.models import Procedure, ProcedureSampleAssociation
        from backend.validators.pydant import PydProcedureSampleAssociation
        # if isinstance(self.source, Procedure):
        iii = 1
        for assoc in self.sort_samples():
            assert isinstance(assoc, ProcedureSampleAssociation)
            sample_source_row = assoc.row
            sample_source_col = assoc.column
            for setting in self.settings:
                _mapping = self.create_mapping(setting)
                for map_destination_col, map_source_column in _mapping.items():
                    if map_source_column != sample_source_col:
                        continue
                    sample = PydProcedureSampleAssociation(
                        row = sample_source_row,
                        column = map_destination_col,
                        is_control=assoc.sample.is_control,
                        sample=assoc.sample.sample_id,
                        procedure=self.dummy_pyd,
                    )
                    sample = self.rank_and_enable(sample=sample, assoc=assoc, iii=iii)
                    iii += 1
                    yield sample

        

__all__ = ["FromPrevious", "ReplicateColumns"]
"""
Contains functions for generating summary reports
"""
from __future__ import annotations
from logging import getLogger
logger = getLogger(f"submissions.{__name__}")
from pandas import DataFrame, ExcelWriter, to_numeric
from pathlib import Path
from datetime import date
from typing import Generator, Tuple, List, TYPE_CHECKING, Any
from tools import convert_row_column_to_well, find_paths_to_value, get_first_blank_df_row, convert_strings
from openpyxl.worksheet.worksheet import Worksheet
import htpy as h
from markupsafe import Markup        
if TYPE_CHECKING:
    from backend.db.models import ClientSubmission, Results


class ReportArchetype(object):
    """
    Made for children to inherit 'write_report", etc.
    """

    def write_report(self, filename: Path | str, obj: Any | None = None):
        """
        Writes info to files.

        :filename (Path | str): Basename of output file
        :type filename: Path | str
        :param obj (Any | None, optional): Parent object. Defaults to None.
        :type obj: Any | None
        """
        if isinstance(filename, str):
            filename = Path(filename)
        filename = filename.absolute()
        self.writer = ExcelWriter(filename.with_suffix(".xlsx"), engine='openpyxl')
        self.df.index += 1
        if not getattr(self, "sheet_name", None):
            self.sheet_name = filename.stem
        self.df.to_excel(self.writer, sheet_name=self.sheet_name)
        self.writer.close()


class ReportMaker(object):

    def __init__(self, start_date: date, end_date: date, organizations: list | None = None):
        from backend.db.models import Procedure 
        self.start_date = start_date
        self.end_date = end_date
        # NOTE: limit defaults to unlimited.
        self.procedures = Procedure.query(start_date=start_date, end_date=end_date)
        if organizations is not None:
            self.procedures = [procedure for procedure in self.procedures if procedure.run.clientsubmission.clientlab.name in organizations]
        self.detailed_df, self.summary_df = self.make_report_xlsx()
        self.html = self.make_report_html(df=self.summary_df)

    def make_report_xlsx(self) -> Tuple[DataFrame, DataFrame]:
        """
        create the dataframe for a report

        :returns: Tuple of detailed and summary dataframes
        :rtype: Tuple[DataFrame, DataFrame]
        """
        if not self.procedures:
            return DataFrame(), DataFrame()
        df = DataFrame.from_records([item.details_dict for item in self.procedures])
        # NOTE: put procedure with the same lab together
        df = df.sort_values("clientlab")
        # NOTE: aggregate cost and sample count columns
        df2 = df.groupby(["clientlab", "proceduretype"]).agg(
            {'proceduretype': 'count', 'cost': 'sum', 'sample_count': 'sum'})
        df2 = df2.rename(columns={"proceduretype": 'run_count'})
        try:
            df = df.drop('id', axis=1)
        except KeyError:
            pass
        df = df.sort_values(['clientlab', "started_date"])
        return df, df2

    def make_report_html(self, df: DataFrame) -> str:

        """
        generates html from the report dataframe

        :param df (DataFrame): input dataframe generated from 'make_report_xlsx' above
        :type df: DataFrame
        :param start_date (date): starting date of the report period
        :type start_date: date
        :param end_date (date): ending date of the report period
        :type end_date: date
        :returns: html string
        :rtype: str
        """
        from webui.components import _plain
        old_lab = ""
        output = []
        for row in df.iterrows():
            lab = row[0][0]
            data = [item for item in row[1]]
            kit = dict(name=row[0][1], cost=data[1], run_count=int(data[0]), sample_count=int(data[2]))
            # NOTE: if this is the same lab as before add together
            if lab == old_lab:
                output[-1]['kits'].append(kit)
                output[-1]['total_cost'] += kit['cost']
                output[-1]['total_samples'] += kit['sample_count']
                output[-1]['total_runs'] += kit['run_count']
            # NOTE: if not the same lab, make a new one
            else:
                adder = dict(lab=lab, kits=[kit], total_cost=kit['cost'], total_samples=kit['sample_count'],
                             total_runs=kit['run_count'])
                output.append(adder)
            old_lab = lab
        money = "${:,.2f}".format
        indent = Markup("&nbsp;" * 4)
        page = h.html[
            h.head[h.title[f"Submissions Report for {self.start_date} to {self.end_date}"]],
            h.body[
                h.h2[f"Submissions Report {self.start_date} to {self.end_date}"],
                h.br,
                h.br,
                ([
                    h.h3[h.u[f"{lab['lab']}:"]],
                    ([h.p[h.b[kit['name']]],
                    h.p[indent, f"Runs: {kit['run_count']}, Samples: {kit['sample_count']}, Cost: {money(kit['cost'])}"]]
                    for kit in lab['kits']),
                    h.p[h.b[h.u["Lab total:"]]],
                    h.p[indent, f"Runs: {lab['total_runs']}, Samples: {lab['total_samples']}, Cost: {money(lab['total_cost'])}"],
                    h.br,
                ] for lab in output),
            ],
        ]
        return _plain(page)

    def write_report(self, filename: Path | str, obj: Any | None = None):
        """
        Writes info to files.

        :param filename (Path | str): Basename of output file
        :type filename: Path | str
        :param obj (QWidget | None, optional): Parent object. Defaults to None.
        :type obj: QWidget | None
        """
        if isinstance(filename, str):
            filename = Path(filename)
        filename = filename.absolute()
        self.writer = ExcelWriter(filename.with_suffix(".xlsx"), engine='openpyxl')
        self.summary_df.to_excel(self.writer, sheet_name="Report")
        self.detailed_df.to_excel(self.writer, sheet_name="Details", index=False)
        self.fix_up_xl()
        self.writer.close()

    def fix_up_xl(self):
        """
        Handles formatting of xl file, mediocrely.
        """
        worksheet: Worksheet = self.writer.sheets['Report']
        for idx, col in enumerate(self.summary_df, start=1):  # NOTE: loop through all columns
            series = self.summary_df[col]
            max_len = max((
                series.astype(str).map(len).max(),  # NOTE: len of largest item
                len(str(series.name))  # NOTE: len of column name/header
            )) + 20  # NOTE: adding a little extra space
            try:
                # NOTE: Convert idx to letter
                col_letter = chr(ord('@') + idx)
                worksheet.column_dimensions[col_letter].width = max_len
            except ValueError as e:
                logger.exception(f"Couldn't resize column {col} due to {e}")
        blank_row = get_first_blank_df_row(self.summary_df) + 1
        for col in range(3, 6):
            col_letter = convert_row_column_to_well(col)
            worksheet.cell(row=blank_row, column=col, value=f"=SUM({col_letter}2:{col_letter}{str(blank_row - 1)})")
        for cell in worksheet['D']:
            if cell.row > 1:
                cell.style = 'Currency'


class TurnaroundMaker(ReportArchetype):

    def __init__(self, start_date: date, end_date: date, submission_types: str):
        from backend.db.models import ClientSubmission
        self.start_date = start_date
        self.end_date = end_date
        # NOTE: Set page size to zero to override limiting query size.
        self.subs = ClientSubmission.query(start_date=start_date, end_date=end_date,
                                   submissiontype=submission_types, page_size=0)
        records = [self.build_record(sub) for sub in self.subs]
        self.df = DataFrame.from_records(records)
        self.sheet_name = "Turnaround"

    @classmethod
    def build_record(cls, sub: ClientSubmission) -> dict:
        """
        Build a turnaround dictionary from a procedure

        :param sub (ClientSubmission): The procedure to be processed.
        :type sub: ClientSubmission
        :returns: A dictionary containing the turnaround information.
        :rtype: dict
        """
        return dict(name=str(sub.submitter_plate_id), days=sub.turnaround_time, submitted_date=sub.submitted_date,
                    completed_date=sub.completed_date, acceptable=sub.met_turnaround_time)
    

class ResultsMaker(ReportArchetype):

    def __init__(self, start_date: date, end_date: date, submission_types: str, include: List[str] = [], **kwargs):
        from backend.db.models import ClientSubmission
        self.start_date = start_date
        self.end_date = end_date
        # NOTE: Set page size to zero to override limiting query size.
        self.subs = ClientSubmission.query(start_date=start_date, end_date=end_date,
                                   submissiontype=submission_types, page_size=0)
        records = []
        for clientsubmission in self.subs:
            for result in clientsubmission.get_procedure_sample_results(include=[s.lower() for s in include]):
                output = self.build_record(result)
                for item in output:
                    records.append(item)
        self.df = DataFrame.from_records(records)
        self.sheet_name = self.__class__.__name__.replace("Maker", "")

    @classmethod
    def build_record(cls, results: Results) -> Generator[dict, None, None]:
        """
        Build a results dictionary from a procedure.

        :param results (Results): The results to be processed.
        :type results: Results
        :returns: A generator yielding dictionaries containing the results information.
        :rtype: Generator[dict, None, None]
        """
        sample = results.sampleprocedureassociation.sample
        match sample.is_control:
            case 1:
                control_type = "Positive Control"
            case -1:
                control_type = "Negative Control"
            case _:
                control_type = "Sample"
        procedure = results.procedure.name
        output = results.result
        output.update(dict(control_type=control_type, procedure=procedure, sample_id=sample.sample_id, submitted_date=results.procedure.run.clientsubmission.submitted_date))
        yield output


class ConcentrationMaker(ResultsMaker):

    def __init__(self, start_date: date, end_date: date, submission_types: str, include: List[str] = [], **kwargs):
        super().__init__(start_date, end_date, submission_types, include, **kwargs)
        try:
            self.df = self.df[self.df["original_sample_conc."].notnull()]
            self.df["original_sample_conc."] = to_numeric(self.df["original_sample_conc."], errors='coerce').fillna(0)
        except KeyError:
            logger.warning("No 'original_sample_conc.' column found in the dataframe. ConcentrationMaker may not function as intended.")
            self.df = self.df.iloc[0:0]


class PCRMaker(ResultsMaker):

    def __init__(self, start_date: date, end_date: date, submission_types: str, include: List[str] = [], **kwargs):
        super().__init__(start_date, end_date, submission_types, include, **kwargs)
        try:
            # 1. Convert non-numbers to NaN (Not a Number)
            self.df['cq'] = to_numeric(self.df['cq'], errors='coerce')
            # 2. Fill all NaN values with -1.0
            self.df['cq'] = self.df['cq'].fillna(-1.0)
        except KeyError:
            logger.warning("No 'cq' column found in the dataframe. PCRMaker may not function as intended.")
    
    @classmethod
    def build_record(cls, results: Results, target_key: str="cq") -> Generator[dict, None, None]:
        """
        Build a PCR results dictionary from a procedure.

        :param results (Results): The results to be processed.
        :type results: Results
        :param target_key (str): The key to extract from the results for PCR data. Defaults to "cq".
        :type target_key: str
        :returns: A generator yielding dictionaries containing the PCR results information.
        :rtype: Generator[dict, None, None]
        """
        output = super().build_record(results)
        for item in output:
            targets = find_paths_to_value(target_key=target_key, data=item)
            for target in targets:
                path = "-".join(target[1])
                target = convert_strings(target[0])
                new_item = {k: v for k, v in item.items() if not isinstance(v, dict)}  # NOTE: keep all non-dict items
                new_item['path'] = path
                new_item.update(target)  # NOTE: add target key-values to the new item
                yield new_item


class ChartReportMaker(ReportArchetype):

    def __init__(self, df: DataFrame):
        self.df = df


__all__ = ["ReportArchetype", "ReportMaker", "TurnaroundMaker", "ResultsMaker", "ConcentrationMaker", "PCRMaker", "ChartReportMaker"]
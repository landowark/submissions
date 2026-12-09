"""
Functions for constructing irida control graphs using plotly.
"""
from __future__ import annotations
from logging import getLogger
logger = getLogger(f"submissions.{__name__}")
from operator import itemgetter
from . import ResultsFigure
from plotly.express import scatter as pxscatter
from pandas import DataFrame


class PCRFigure(ResultsFigure):

    def construct_chart(self, df: DataFrame, **kwargs):
        check = super().construct_chart(df=df, **kwargs)
        if not check:
            scatter = pxscatter()
            hover_template = None
        else:
            hover_template = (
                "<b>Sample: %{customdata[1]}</b><br>"
                "Target: %{customdata[2]}<br>"
                "Procedure: %{customdata[3]}<br>"
                "CQ Value: %{y:,.2f}<br>"
                "Date: %{customdata[0]}<extra></extra>"
            )
            scatter = pxscatter(
                data_frame=self.df, 
                x='x_pos', 
                y="cq",
                custom_data=['submitted_date', 'sample_id', 'path', 'procedure'],
                color="control_type",
                color_discrete_map={"Positive Control": "red", "Negative Control": "green", "Sample":"orange"}
            )
        self.add_traces(scatter.data)
        traces = sorted(scatter.data, key=itemgetter("name"))
        for trace in traces:
            self.add_trace(trace)
        if hover_template is not None:
            self.update_traces(hovertemplate=hover_template)
            self.update_layout(hovermode='closest')
        self.update_yaxes(title_text="CQ Value")
        # Map the numeric ticks back to readable dates
        unique_days = self.df[['x_pos', 'procedure', 'truncated_procedure']].drop_duplicates()
        self.update_xaxes(
            type='linear',
            tickmode='array',
            tickvals=unique_days['x_pos'].tolist(),
            ticktext=unique_days['truncated_procedure'].tolist(),
        )
        self.update_traces(marker={'size': 15})
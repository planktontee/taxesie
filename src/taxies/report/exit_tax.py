from datetime import datetime
from decimal import ROUND_HALF_EVEN, Decimal
from enum import Enum, auto
from functools import cached_property
from typing import Any, Callable, Dict, List

import pandas as pd
from pydantic import BaseModel, field_serializer

from taxies.transaction.model import ExecutedTransaction
from taxies.transaction.replayer import Replayer, years_range_for_transactions
from taxies.utils.console import console


class ReportEntry(BaseModel):
    ticker: str
    name: str
    buy_time: datetime
    sell_time: datetime
    executed_shares: Decimal
    transaction_currency: str = 'EUR'
    buy_share_price: Decimal
    sell_share_price: Decimal
    buy_total: Decimal
    sell_total: Decimal
    buy_gross_total: Decimal
    sell_gross_total: Decimal
    duties_paid: Decimal
    result: Decimal
    gross_result: Decimal
    taxable_total: Decimal

    @field_serializer('buy_time', 'sell_time')
    def serialize_dt(self, dt: datetime) -> str:
        return dt.isoformat()

    @field_serializer(
        'executed_shares', 'buy_share_price', 'sell_share_price', 
        'buy_total', 'sell_total', 'buy_gross_total', 'sell_gross_total', 'duties_paid', 
        'gross_result', 'result', 'taxable_total'
    )
    def serialize_decimal(self, d: Decimal) -> str:
        return str(d.quantize(Decimal('0.01'), rounding=ROUND_HALF_EVEN))


class TaxResult(BaseModel):
    name: str
    total_disposals: int = 0
    gross_gains: Decimal = Decimal('0')
    period_losses: Decimal = Decimal('0')
    total_proceeds: Decimal = Decimal('0')
    tax_due_estimated: Decimal = Decimal('0')

    @classmethod
    def from_df(cls, df: pd.DataFrame, name) -> 'TaxResult':
        # Using string conversion to Decimal to avoid float precision issues
        gains = sum((Decimal(str(x)) for x in df['Taxable total']), Decimal(0))
        period_losses = sum(
            (
                Decimal(str(x))
                for x in df['Result']
                if Decimal(str(x)) < 0
            ),
            Decimal(0)
        )
        proceeds = sum((Decimal(str(x)) for x in df['Sell total']), Decimal(0))

        taxable_after = max(Decimal('0'), gains)

        return cls(
            name=name,
            total_disposals=len(df),
            gross_gains=gains,
            period_losses=period_losses,
            total_proceeds=proceeds,
            # TODO: move calculation to sum method
            tax_due_estimated=(taxable_after * Decimal('0.41')).quantize(Decimal('0.01'), rounding=ROUND_HALF_EVEN),
        )

    @field_serializer(
        'gross_gains', 'period_losses', 'total_proceeds', 'tax_due_estimated',
    )
    def serialize_decimal(self, d: Decimal) -> str:
        return str(d.quantize(Decimal('0.01'), rounding=ROUND_HALF_EVEN))

    
def build_exit_tax_report(
    executed_transactions: List[ExecutedTransaction]
) -> pd.DataFrame:
    report_entries: List[ReportEntry] = []
    for ex_tr in executed_transactions:
        buy_transaction = ex_tr.buy_transaction
        sell_transaction = ex_tr.sell_transaction

        raw_buy_total = ex_tr.executed_buy_price
        raw_sell_total = ex_tr.executed_sell_price

        taxable_total = max(Decimal('0'), ex_tr.result)

        report_entries.append(
            ReportEntry(
                ticker=sell_transaction.ticker,
                name=sell_transaction.name,
                buy_time=buy_transaction.time,
                sell_time=sell_transaction.time,
                executed_shares=ex_tr.executed_shares,
                transaction_currency='EUR',
                buy_share_price=buy_transaction.price,
                sell_share_price=sell_transaction.price,
                buy_total=raw_buy_total,
                sell_total=raw_sell_total,
                buy_gross_total=ex_tr.gross_executed_buy_price,
                sell_gross_total=ex_tr.gross_executed_sell_price,
                duties_paid=ex_tr.duties_paid,
                result=ex_tr.result,
                gross_result=ex_tr.gross_result,
                taxable_total=taxable_total
            )
        )

    data = [entry.model_dump(mode='json') for entry in report_entries]
    df = pd.DataFrame(data)
    df.columns = [col.replace('_', ' ').capitalize() for col in df.columns]
    return df.sort_values(
        by=['Ticker', 'Sell time'],
        ascending=[True, True],
    )


class ReportKey(BaseModel, frozen=True):
    year: int


class ExitTaxReport:
    def __init__(self, df_report: pd.DataFrame, tax_result: TaxResult):
        self.df_report = df_report
        self.tax_result = tax_result

    @classmethod
    def create(
        cls,
        year: int,
        executed_transactions: List[ExecutedTransaction],
    ) -> 'ExitTaxReport':
        df_report = build_exit_tax_report(
            executed_transactions=executed_transactions
        )
        result = TaxResult.from_df(df_report, ExitTaxReport.report_name(year))
        return ExitTaxReport(df_report=df_report, tax_result=result)

    @classmethod
    def report_name(cls, year: int) -> str:
        return f"{str(year)} - Yearly"


class ExitTaxReporter:
    def __init__(self, replayer: Replayer):
        self.replayer = replayer

    @cached_property
    def reports(self) -> Dict[ReportKey, ExitTaxReport]:
        executed_transactions = self.replayer.executed_exit_tax_transactions
        reports: Dict[ReportKey, ExitTaxReport] = {}

        for year in years_range_for_transactions(executed_transactions):
            ex_tr_for_period = [
                ex_tr
                for ex_tr in executed_transactions
                if ex_tr.sell_transaction.time.year == year
            ]

            if not ex_tr_for_period:
                console().print(f"{ExitTaxReport.report_name(year)} - no transactions")
                continue

            report_key = ReportKey(year=year)
            report = ExitTaxReport.create(
                year=year,
                executed_transactions=ex_tr_for_period
            )
            reports[report_key] = report
        
        return reports

from datetime import datetime
from decimal import ROUND_HALF_EVEN, Decimal
from enum import Enum, auto
from functools import cached_property
from typing import Any, Callable, Dict, List

import pandas as pd
from pydantic import BaseModel, field_serializer

from taxies.transaction.model import ExecutedTransaction, TaxMode
from taxies.transaction.replayer import Replayer, years_range_for_transactions
from taxies.utils.console import console


def jan1_to_nov30_filter(year: int, ex_tr: ExecutedTransaction) -> bool:
    jan1 = datetime(year, 1, 1, 0, 0, 0)
    nov30 = datetime(year, 11, 30, 0, 0, 0)
    return jan1 <= ex_tr.sell_transaction.time <= nov30

def dec1_to_dec30_filter(year: int, ex_tr: ExecutedTransaction) -> bool:
    dec1 = datetime(year, 12, 1, 0, 0, 0)
    dec31 = datetime(year, 12, 31, 0, 0, 0)
    return dec1 <= ex_tr.sell_transaction.time <= dec31

def yearly_filter(year: int, ex_tr: ExecutedTransaction) -> bool:
    return ex_tr.sell_transaction.time.year == year


class ReportFlavour(Enum):
    JAN1_TO_NOV30 = auto()
    DEC1_TO_DEC31 = auto()
    YEARLY = auto()

    @cached_property
    def time_filter(self) -> Callable[[int, ExecutedTransaction], bool]:
        match self:
            case ReportFlavour.JAN1_TO_NOV30: return jan1_to_nov30_filter
            case ReportFlavour.DEC1_TO_DEC31: return dec1_to_dec30_filter
            case ReportFlavour.YEARLY: return yearly_filter
            case _: assert(False)
    
    def filter(self, year: int, executed_transaction: ExecutedTransaction) -> bool:
        return self.time_filter(year, executed_transaction)

    @cached_property
    def report_name_suffix(self) -> str:
        match self:
            case ReportFlavour.JAN1_TO_NOV30: return 'Jan 1 to Nov 30'
            case ReportFlavour.DEC1_TO_DEC31: return 'Dec 1 to Dec 31'
            case ReportFlavour.YEARLY: return 'Jan1 to Dec 31'
            case _: assert(False)

    def report_name(self, year: int) -> str:
        return f"{str(year)} - {self.report_name_suffix}"


class ReportKey(BaseModel, frozen=True):
    year: int
    report_flavour: ReportFlavour


class ReportEntry(BaseModel):
    tax_mode: TaxMode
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
    quarantined_shares: Decimal
    quarantined_total: Decimal
    offsetable_shares: Decimal
    # might need to check withheld taxes
    inherited_wash_loss: Decimal
    adjusted_buy_total: Decimal
    adjusted_result: Decimal
    taxable_total: Decimal
    offsetable_total: Decimal

    @field_serializer('buy_time', 'sell_time')
    def serialize_dt(self, dt: datetime) -> str:
        return dt.isoformat()

    @field_serializer(
        'executed_shares', 'buy_share_price', 'sell_share_price', 
        'buy_total', 'sell_total', 'buy_gross_total', 'sell_gross_total', 'duties_paid', 
        'gross_result', 'result', 'quarantined_shares',
        'quarantined_total', 'offsetable_shares', 'taxable_total',
        'offsetable_total', 'inherited_wash_loss', 'adjusted_buy_total',
        'adjusted_result'
    )
    def serialize_decimal(self, d: Decimal) -> str:
        return str(d.quantize(Decimal('0.01'), rounding=ROUND_HALF_EVEN))



class TaxResult(BaseModel):
    name: str
    total_disposals: int = 0
    gross_gains: Decimal = Decimal('0')
    period_losses: Decimal = Decimal('0')
    allowable_losses: Decimal = Decimal('0')
    net_gain_before_exemption: Decimal = Decimal('0')
    taxable_gain_after_exemption: Decimal = Decimal('0')
    total_quarantined_deferred: Decimal = Decimal('0')
    total_proceeds: Decimal = Decimal('0')
    tax_due_estimated: Decimal = Decimal('0')
    started_loss_carry_over: Decimal = Decimal('0')
    loss_carry_over: Decimal = Decimal('0')

    @classmethod
    def from_df(cls, df: pd.DataFrame, name: str, loss_carry_over: Decimal) -> 'TaxResult':
        # Using string conversion to Decimal to avoid float precision issues
        gains = sum((Decimal(str(x)) for x in df['Taxable total']), Decimal(0))
        period_losses = sum((Decimal(str(x)) for x in df['Offsetable total']), Decimal(0))
        proceeds = sum((Decimal(str(x)) for x in df['Sell total']), Decimal(0))
        # Quarantined is just informative because shares are altered in the report
        quarantined = sum((Decimal(str(x)) for x in df['Quarantined total']), Decimal(0))

        net_before = gains - period_losses
        exemption = Decimal('1270.00')
        new_loss_carry_over = loss_carry_over 

        if net_before <= 0:
            # Current year resulted in a net loss
            new_loss_carry_over += abs(net_before)
            taxable_after = Decimal('0.00')
        else:
            # Current year resulted in a net gain
            # 2. Offset with Carry Over Loss first
            used_loss = min(net_before, new_loss_carry_over)
            new_loss_carry_over -= used_loss
            
            gain_after_loss_offset = net_before - used_loss
            
            # 3. Apply the annual exemption to the remaining gain
            taxable_after = max(Decimal('0.00'), gain_after_loss_offset - exemption)

        return cls(
            name=name,
            total_disposals=len(df),
            gross_gains=gains,
            period_losses=period_losses,
            allowable_losses=period_losses + loss_carry_over,
            net_gain_before_exemption=net_before,
            taxable_gain_after_exemption=taxable_after,
            total_quarantined_deferred=quarantined,
            total_proceeds=proceeds,
            tax_due_estimated=(taxable_after * Decimal('0.33')).quantize(Decimal('0.01'), rounding=ROUND_HALF_EVEN),
            started_loss_carry_over=loss_carry_over,
            loss_carry_over=abs(new_loss_carry_over),
        )

    @field_serializer(
        'gross_gains', 'allowable_losses', 'net_gain_before_exemption',
        'taxable_gain_after_exemption', 'total_quarantined_deferred',
        'total_proceeds', 'tax_due_estimated'
    )
    def serialize_decimal(self, d: Decimal) -> str:
        return str(d.quantize(Decimal('0.01'), rounding=ROUND_HALF_EVEN))

    
def build_cgt_report(
    replayer: Replayer,
    executed_transactions: List[ExecutedTransaction]
) -> pd.DataFrame:
    report_entries: List[ReportEntry] = []
    for ex_tr in executed_transactions:
        buy_transaction = ex_tr.buy_transaction
        sell_transaction = ex_tr.sell_transaction

        # 1. Calculate the Adjusted Base (Market Price + Inherited Wash Loss)
        inherited_loss = replayer.get_washup_loss_offset(buy_transaction)
        raw_buy_total = ex_tr.executed_buy_price
        raw_sell_total = ex_tr.executed_sell_price

        adj_buy_total = raw_buy_total + inherited_loss
        adj_result = raw_sell_total - adj_buy_total

        # 2. Handle Current Quarantine (Wash Sale triggered by THIS disposal)
        quaranted_shares = Decimal('0')
        quarantined_total = Decimal('0')

        reconciled = replayer.get_reconciled_loss(ex_tr)
        if reconciled is not None:
            quaranted_shares = reconciled.quarantined_shares
            # If we have an adjusted loss, the quarantined portion must reflect the adjusted loss per share
            if adj_result < 0:
                adj_lps = abs(adj_result) / ex_tr.executed_shares
                quarantined_total = quaranted_shares * adj_lps
            else:
                quarantined_total = Decimal('0')

        # 3. Final Taxable vs Offsetable Logic
        # Taxable: Only if the result is positive AFTER accounting for inherited losses
        taxable_total = adj_result if adj_result > 0 else Decimal('0')

        # Offsetable: The loss you can actually use NOW 
        # (Total Adjusted Loss - What is being Quarantined/Deferred again)
        if adj_result < 0:
            offsetable_total = abs(adj_result) - quarantined_total
            offsetable_shares = ex_tr.executed_shares - quaranted_shares
        else:
            offsetable_total = Decimal('0')
            offsetable_shares = Decimal('0')

        report_entries.append(
            ReportEntry(
                tax_mode=ex_tr.tax_mode,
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
                quarantined_shares=quaranted_shares,
                quarantined_total=quarantined_total,
                offsetable_shares=offsetable_shares,
                taxable_total=taxable_total,
                offsetable_total=offsetable_total,
                inherited_wash_loss=inherited_loss,
                adjusted_buy_total=adj_buy_total,
                adjusted_result=adj_result
            )
        )

    data = [entry.model_dump(mode='json') for entry in report_entries]
    df = pd.DataFrame(data)
    df.columns = [col.replace('_', ' ').capitalize() for col in df.columns]
    return df.sort_values(
        by=['Ticker', 'Sell time'],
        ascending=[True, True],
    )


class CGTTaxReport:
    def __init__(self, df_report: pd.DataFrame, tax_result: TaxResult):
        self.df_report = df_report
        self.tax_result = tax_result
    
    @cached_property
    def loss_carry_over(self):
        return self.tax_result.loss_carry_over

    @classmethod
    def create(
        cls,
        loss_carry_over: Decimal,
        year: int,
        report_flavour: ReportFlavour,       
        replayer: Replayer,
        executed_transactions: List[ExecutedTransaction],
    ) -> 'CGTTaxReport':
        df_report = build_cgt_report(
            replayer=replayer,
            executed_transactions=executed_transactions
        )
        result = TaxResult.from_df(df_report, report_flavour.report_name(year), loss_carry_over)
        return CGTTaxReport(df_report=df_report, tax_result=result)


class CGTReporter:
    def __init__(self, replayer: Replayer):
        self.replayer = replayer

    @cached_property
    def reports(self) -> Dict[ReportKey, CGTTaxReport]:
        executed_transactions = self.replayer.executed_transactions
        reports: Dict[ReportKey, CGTTaxReport] = {}

        yearly_loss_carry_over = Decimal(0)
        for year in years_range_for_transactions(executed_transactions):
            period_loss_carry_over = yearly_loss_carry_over
            for report_flavour in [ReportFlavour.JAN1_TO_NOV30, ReportFlavour.DEC1_TO_DEC31]:
                ex_tr_for_period = [
                    ex_tr 
                    for ex_tr in executed_transactions
                    if report_flavour.filter(year, ex_tr)
                ]

                if not ex_tr_for_period:
                    console().print(f"{report_flavour.report_name(year)} - no transactions")
                    continue
            
                report_key = ReportKey(
                    year=year,
                    report_flavour=report_flavour
                )
                report = CGTTaxReport.create(
                    loss_carry_over=period_loss_carry_over,
                    year=year,
                    report_flavour=report_flavour,
                    replayer=self.replayer,
                    executed_transactions=ex_tr_for_period
                )
                reports[report_key] = report
                period_loss_carry_over = report.loss_carry_over
                    
            # yearly report uses its own counter
            report_flavour = ReportFlavour.YEARLY
            ex_tr_for_period = [
                ex_tr
                for ex_tr in executed_transactions
                if report_flavour.filter(year, ex_tr)
            ]

            if not ex_tr_for_period:
                console().print(f"{report_flavour.report_name(year)} - no transactions")
                continue

            report_key = ReportKey(
                year=year,
                report_flavour=report_flavour
            )
            report = CGTTaxReport.create(
                loss_carry_over=yearly_loss_carry_over,
                year=year,
                report_flavour=report_flavour,
                replayer=self.replayer,
                executed_transactions=ex_tr_for_period
            )
            reports[report_key] = report
            yearly_loss_carry_over = report.loss_carry_over
        
        return reports
                
    
    
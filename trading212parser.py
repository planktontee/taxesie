#!/usr/bin/env python
# coding: utf-8

# In[1]:


import pandas as pd
import pathlib
from enum import StrEnum
from collections import defaultdict
from pydantic import BaseModel, Field, field_validator, computed_field, ValidationError, model_validator, field_serializer
from datetime import datetime, timedelta
import math
from typing import Optional, Literal, Union, Annotated, List, cast, Dict
from pprint import pprint
import json
from rich.console import Console
from decimal import Decimal, ROUND_HALF_EVEN
from datetime import datetime, timezone
from itertools import chain


console = Console(no_color=True, highlighter=None)


# In[2]:


TRANSACTIONS_PATH = pathlib.Path('transactions/trading212')


# In[3]:


column_renames = {
    'No. of shares': 'NoOfShares',
    'Price / share': 'PricePerShare',
    'Currency (Price / share)': 'CurrencyPricePerShare',
    'Exchange rate': 'ExchangeRate',
    'Currency (Result)': 'CurrencyResult',
    'Currency (Total)': 'CurrencyTotal',
    'Withholding tax': 'WithholdingTax',
    'Currency (Withholding tax)': 'CurrencyWithholdingTax',
    'Stamp duty reserve tax': 'StampDutyReserveTax',
    'Currency (Stamp duty reserve tax)': 'CurrencyStampDutyReserveTax',
    'Transaction fee': 'TransactionFee',
    'Finra fee': 'FinraFee',
    'Currency conversion fee': 'CurrencyConversionFee',
    'Currency (Currency conversion fee)': 'CurrencyConversionFeeCurrency',
    'Currency (Transaction fee)': 'TransactionFeeCurrency',
    'Currency (Finra fee)': 'FinraFeeCurrency'
}


# In[4]:


class ActionType(StrEnum):
    INTEREST_ON_CASH = 'Interest on cash'
    MARKET_BUY = 'Market buy'
    LIMIT_BUY = 'Limit buy'
    LIMIT_SELL = 'Limit sell'
    MARKET_SELL = 'Market sell'
    DEPOSIT = 'Deposit'
    DIVIDEND = 'Dividend (Dividend)'
    WITHDRAWAL = 'Withdrawal'
    RESULT_ADJUSTMENT = 'Result adjustment'
    LENDING_INTEREST = 'Lending interest'
    DIVIDEND_MANUFACTURED = 'Dividend (Dividend manufactured payment)'

    @classmethod
    def from_str(cls, label):
        return cls(label)

    def is_sell(self):
        return self in [ActionType.LIMIT_SELL, ActionType.MARKET_SELL]

    def is_purchase(self):
        return self in [ActionType.MARKET_BUY, ActionType.LIMIT_BUY]



# In[5]:


class TaxMode(StrEnum):
    FIFO = 'FIFO'
    LIFO = 'LIFO'


# In[6]:


EMPTY_TICKER_ACTIONS = [ActionType.DEPOSIT, ActionType.INTEREST_ON_CASH, ActionType.WITHDRAWAL, ActionType.LENDING_INTEREST, ActionType.RESULT_ADJUSTMENT]
DIVIDEND_ACTIONS = [ActionType.DIVIDEND, ActionType.DIVIDEND_MANUFACTURED]


# In[7]:


class Transaction(BaseModel, frozen=True):
    action: ActionType = Field(alias="Action")
    time: datetime = Field(alias="Time")
    ticker: str = Field(alias="Ticker")
    name: str = Field(alias="Name")
    shares: Decimal = Field(alias="NoOfShares")
    price: Decimal = Field(alias="PricePerShare")
    price_per_share_currency: str = Field(alias="CurrencyPricePerShare")
    fx_rate: Decimal = Field(alias="ExchangeRate")
    fx_fee: Decimal = Field(alias="CurrencyConversionFee", default=None, validate_default=True)
    finra_fee: Decimal = Field(alias="FinraFee", default=None, validate_default=True)
    stamp_duty_fee: Decimal = Field(alias="StampDutyReserveTax", default=None, validate_default=True)
    transaction_fee: Decimal = Field(alias="TransactionFee", default=None, validate_default=True)
    target_fx_currency: Optional[str] = Field(alias="CurrencyConversionFeeCurrency")
    tax_withholding: Optional[Decimal] = Field(alias="WithholdingTax")
    raw_total: Decimal = Field(alias="Total", exclude=True)

    @field_validator('fx_rate', mode='after')
    @classmethod
    def transform_to_reciprocal(cls, v: float) -> Decimal:
        return Decimal('1') / Decimal(v)

    @field_validator('tax_withholding', 'target_fx_currency', mode='before')
    @classmethod
    def transform_nan(cls, v: any) -> Optional[any]:
        if pd.isna(v):
            return None
        return v

    @field_validator('fx_fee', 'finra_fee', 'transaction_fee', 'stamp_duty_fee', mode='before')
    @classmethod
    def normalize_to_zero(cls, v: any) -> Decimal:
        if v is None or pd.isna(v):
            return Decimal(0.0)
        return Decimal(v)

    @computed_field
    @property
    def duties_paid(self) -> Decimal:
        return (
            self.fx_fee + 
            self.finra_fee + 
            self.transaction_fee + 
            self.stamp_duty_fee
        )

    @computed_field
    @property
    def total(self) -> Decimal:
        total = self.shares * self.price * self.fx_rate
        if self.action.is_sell():
            return total - self.duties_paid
        else:
            return total + self.duties_paid

    @computed_field
    @property
    def gross_total(self) -> Decimal:
        return self.shares * self.price * self.fx_rate

    @model_validator(mode='after')
    def normalize_end(self) -> 'Transaction':
        if self.fx_rate == 1.0 and self.fx_fee is None:
            self.target_fx_currency = self.price_per_share_currency
        return self

    @model_validator(mode='after')
    def audit_total(self) -> 'Transaction':
        # Now you have access to self.total_from_csv
        # using the reciprocal rate calculated in your fx_rate validator
        calculated = round(self.total, 2)
        reported = round(self.raw_total, 2)

        if not math.isclose(calculated, reported, abs_tol=0.05):
            raise ValueError(f"Audit failed: Calc {calculated} vs CSV {reported}")

        return self

    def price_for_shares(self, shares: Decimal) -> Decimal:
        return shares * self.total / self.shares

    def gross_price_for_shares(self, shares: Decimal) -> Decimal:
        return shares * self.price * self.fx_rate


# In[8]:


class ExecutedTransaction(BaseModel, frozen=True):
    executed_shares: Decimal
    tax_mode: TaxMode
    buy_transaction: Transaction
    sell_transaction: Transaction
    sell_transaction_idx: int

    @field_validator('buy_transaction', mode='before')
    @classmethod
    def validate_buy_transaction(cls, transaction: Transaction) -> Transaction:
        if not transaction.action.is_purchase():
            raise ValidationError('Given buy_transaction is not a valid purchase')
        return transaction

    @field_validator('sell_transaction', mode='before')
    @classmethod
    def validate_sell_transaction(cls, transaction: Transaction) -> Transaction:
        if not transaction.action.is_sell():
            raise ValidationError('Given buy_transaction is not a valid purchase')
        return transaction

    @computed_field
    @property
    def executed_buy_price(self) -> Decimal:
        return self.buy_transaction.price_for_shares(self.executed_shares)

    @computed_field
    @property
    def gross_executed_buy_price(self) -> Decimal:
        return self.buy_transaction.gross_price_for_shares(self.executed_shares)

    @computed_field
    @property
    def executed_sell_price(self) -> Decimal:
        return self.sell_transaction.price_for_shares(self.executed_shares)

    @computed_field
    @property
    def gross_executed_sell_price(self) -> Decimal:
        return self.sell_transaction.gross_price_for_shares(self.executed_shares)

    @computed_field
    @property
    def result(self) -> Decimal:
        return self.executed_sell_price - self.executed_buy_price

    @computed_field
    @property
    def gross_result(self) -> Decimal:
        return self.gross_executed_sell_price - self.gross_executed_buy_price

    @computed_field
    @property
    def duties_paid(self) -> Decimal:
        return self.sell_transaction.duties_paid + self.buy_transaction.duties_paid

    @computed_field
    @property
    def hadLoss(self) -> bool:
        return self.result < 0


# In[9]:


class UntouchedTransaction(BaseModel):
    state: Literal["untouched"] = "untouched"

class PartialTransaction(BaseModel):
    state: Literal["partial"] = "partial"
    shares: Decimal
    history: List[ExecutedTransaction]

class CompletedTransaction(BaseModel):
    state: Literal["completed"] = "completed"
    history: List[ExecutedTransaction]


# The Tagged Union (Discriminated Union)
TransactionState = Annotated[
    Union[UntouchedTransaction, PartialTransaction, CompletedTransaction], 
    Field(discriminator="state")
]


# In[10]:


def parse_transactions(path: pathlib.Path = TRANSACTIONS_PATH) -> Dict[str, List[Transaction]]:
    transaction_files = [open(f, 'rb') for f in path.iterdir() if f.is_file()]
    ticker_transactions = defaultdict(list)
    for f in transaction_files:
        csv = pd.read_csv(f)
        csv = csv.rename(columns=column_renames)
        for row in csv.itertuples():
            if row.Action not in EMPTY_TICKER_ACTIONS and row.Action not in DIVIDEND_ACTIONS:
                try:
                    ticker_transactions[row.Ticker].append(Transaction(**row._asdict()))
                except ValidationError as e:
                    print(row)
                    raise e

    for values in ticker_transactions.values():
        values.sort(key=lambda v: v.time)

    # Post parse validations for sanity
    for k, v in ticker_transactions.items():
        if pd.isna(k):
            assert(false)
        for tr in v:
            if tr.tax_withholding is not None:
                assert(False)

    return ticker_transactions


# In[11]:


LIFO_TIME = timedelta(weeks=4)

# This loop assumes transactions are sorted
def close_purchase(
    v: List[Transaction],
    idx: int,
    transaction_state: Dict[Transaction, TransactionState],
):
    sell_transaction = v[idx]
    tax_mode = TaxMode.LIFO
    reminder = sell_transaction.shares
    visited = 0
    i = idx - 1
    while visited < idx:
        if reminder <= 0:
            break

        transaction = v[i]
        if not transaction.action.is_purchase():
            visited += 1
            if tax_mode == TaxMode.LIFO:
                i -= 1
            else:
                i += 1
            continue

        state = transaction_state[transaction]
        if isinstance(state, CompletedTransaction):
            visited += 1
            if tax_mode == TaxMode.LIFO:
                i -= 1
            else:
                i += 1
            continue

        if tax_mode == TaxMode.LIFO and sell_transaction.time - transaction.time > LIFO_TIME:
            tax_mode = TaxMode.FIFO
            i = 0
            # we dont visit this guy, we leave it for later
            continue

        if isinstance(state, UntouchedTransaction):
            new_reminder = reminder - transaction.shares
            if new_reminder >= 0:
                transaction_state[transaction] = CompletedTransaction(
                    history=[
                        ExecutedTransaction(
                            executed_shares=transaction.shares,
                            tax_mode=tax_mode,
                            buy_transaction=transaction,
                            sell_transaction=sell_transaction,
                            sell_transaction_idx=idx,
                        )
                    ]
                )
            else:
                state_shares = transaction.shares - reminder
                transaction_state[transaction] = PartialTransaction(
                    history=[
                        ExecutedTransaction(
                            executed_shares=reminder,
                            tax_mode=tax_mode,
                            buy_transaction=transaction,
                            sell_transaction=sell_transaction,
                            sell_transaction_idx=idx,
                        )
                    ],
                    shares=state_shares
                )
            reminder = new_reminder
        else:
            state = cast(PartialTransaction, state)
            new_reminder = reminder - state.shares
            if new_reminder >= 0:
                transaction_state[transaction] = CompletedTransaction(
                    history=[
                        *state.history,
                        ExecutedTransaction(
                            executed_shares=state.shares,
                            tax_mode=tax_mode,
                            buy_transaction=transaction,
                            sell_transaction=sell_transaction,
                            sell_transaction_idx=idx,
                        )
                    ]
                )
            else:
                state_shaes = state.shares - reminder
                transaction_state[transaction] = PartialTransaction(
                    history=[
                        *state.history,
                        ExecutedTransaction(
                            executed_shares=reminder,
                            tax_mode=tax_mode,
                            buy_transaction=transaction,
                            sell_transaction=sell_transaction,
                            sell_transaction_idx=idx,
                        )
                    ],
                    shares=state_shaes
                )
            reminder = new_reminder

        if tax_mode == TaxMode.LIFO:
            i -= 1
        else:
            i += 1
        visited += 1


# In[12]:


def close_purchases(ticker_transactions: Dict[str, List[Transaction]]) -> Dict[Transaction, TransactionState]:
    transaction_states: Dict[Transaction, TransactionState] = defaultdict(UntouchedTransaction)
    for k, v in ticker_transactions.items():
        for i in range(len(v)):
            transaction = v[i]
            if transaction.action.is_sell():
                close_purchase(v, i, transaction_states)
    return transaction_states


# In[13]:


class QuarantineEntry(BaseModel):
    buy_transaction: Transaction
    shares_consumed: Decimal

class ReconciledLoss(BaseModel):
    executed_transaction: ExecutedTransaction
    quarantine_history: List[QuarantineEntry]

    @property
    def _loss_per_share(self) -> Decimal:
        # Total loss is usually negative in 'result', so we use abs()
        total_loss = abs(self.executed_transaction.result)
        return total_loss / self.executed_transaction.executed_shares

    @computed_field
    @property
    def quarantined_shares(self) -> Decimal:
        return sum(entry.shares_consumed for entry in self.quarantine_history)

    @computed_field
    @property
    def quarantined_total(self) -> Decimal:
        return self.quarantined_shares * self._loss_per_share

    @computed_field
    @property
    def offsetable_shares(self) -> Decimal:
        return self.executed_transaction.executed_shares - self.quarantined_shares

    @computed_field
    @property
    def offsetable_total(self) -> Decimal:
        # This is the 'Allowable Loss' you can actually use now
        return self.offsetable_shares * self._loss_per_share


# In[14]:


RECONCILIATION_TIME = timedelta(weeks=4)

def reconcile_4_week_losses(
    ticker_transactions: List[Transaction], 
    executed_losses: List[ExecutedTransaction]
) -> Dict[ExecutedTransaction, ReconciledLoss]:

    reconciliations = {}
    # Track available shares for every buy in the list
    buy_pool = {t: t.shares for t in ticker_transactions if t.action.is_purchase()}

    for ex_loss in executed_losses:
        # Rule: Only track losses that are specifically LIFO (per Sec 581 requirements)
        # Note: In Ireland, if it's a loss within 4 weeks, it's LIFO by law.
        if not ex_loss.hadLoss:
            continue

        sell_time = ex_loss.sell_transaction.time
        window_end = sell_time + RECONCILIATION_TIME
        shares_needed = ex_loss.executed_shares

        quarantine_history: List[QuarantineEntry] = []

        # Optimization: Start searching from the index right after this sell
        for i in range(ex_loss.sell_transaction_idx + 1, len(ticker_transactions)):
            if shares_needed <= 0:
                break

            t = ticker_transactions[i]

            if not t.action.is_purchase():
                continue

            if t.time > window_end:
                # We will just to the next ex_loss
                break

            available = buy_pool[t]
            if available <= 0:
                continue

            take = min(available, shares_needed)

            quarantine_history.append(QuarantineEntry(buy_transaction=t, shares_consumed=take))

            buy_pool[t] -= take 
            shares_needed -= take

        if quarantine_history:
            reconciliations[ex_loss] = ReconciledLoss(executed_transaction=ex_loss, quarantine_history=quarantine_history)

    return reconciliations

def reconcile_4_week_losses_for_tickers(ticker_transactions: Dict[str, List[Transaction]], executed_transaction: List[ExecutedTransaction]) -> Dict[ExecutedTransaction, ReconciledLoss]:
    ticker_executed_transactions: Dict[str, List[ExecutedTransaction]] = defaultdict(list)
    for ex_tr in executed_transactions:
        ticker_executed_transactions[ex_tr.sell_transaction.ticker].append(ex_tr)

    reconciled_executed_transactions: Dict[ExecutedTransaction, ReconciledLoss] = {}
    for ticker, transactions in ticker_transactions.items():
        reconciled_executed_transactions.update(reconcile_4_week_losses(transactions, ticker_executed_transactions[ticker]))

    return reconciled_executed_transactions


# In[15]:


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


# In[16]:


def build_cgt_report(executed_transactions: List[ExecutedTransaction], reconciled_transactions: Dict[ExecutedTransaction, ReconciledLoss]) -> pd.DataFrame:
    # wash sale rollover
    inherited_loss_map: Dict[Transaction, Decimal] = {}
    for reconciled in reconciled_transactions.values():
        lps = reconciled._loss_per_share
        for q_entry in reconciled.quarantine_history:
            buy_ref = q_entry.buy_transaction
            inherited_loss_map[buy_ref] = inherited_loss_map.get(buy_ref, Decimal('0')) + (q_entry.shares_consumed * lps)

    report_entries: List[ReportEntry] = []
    for ex_tr in executed_transactions:
        buy_transaction = ex_tr.buy_transaction
        sell_transaction = ex_tr.sell_transaction

        # 1. Calculate the Adjusted Base (Market Price + Inherited Wash Loss)
        inherited_loss = inherited_loss_map.get(buy_transaction, Decimal('0'))
        raw_buy_total = ex_tr.executed_buy_price
        raw_sell_total = ex_tr.executed_sell_price

        adj_buy_total = raw_buy_total + inherited_loss
        adj_result = raw_sell_total - adj_buy_total

        # 2. Handle Current Quarantine (Wash Sale triggered by THIS disposal)
        quaranted_shares = Decimal('0')
        quarantined_total = Decimal('0')

        if ex_tr in reconciled_transactions:
            reconciled = reconciled_transactions[ex_tr]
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


# In[17]:


class TaxResult(BaseModel):
    total_disposals: int = 0
    gross_gains: Decimal = Decimal('0')
    allowable_losses: Decimal = Decimal('0')
    net_gain_before_exemption: Decimal = Decimal('0')
    taxable_gain_after_exemption: Decimal = Decimal('0')
    total_quarantined_deferred: Decimal = Decimal('0')
    total_proceeds: Decimal = Decimal('0')
    tax_due_estimated: Decimal = Decimal('0')

    @classmethod
    def from_df(cls, df: pd.DataFrame) -> 'TaxResult':
        # Using string conversion to Decimal to avoid float precision issues
        gains = sum(Decimal(str(x)) for x in df['Taxable total'])
        losses = sum(Decimal(str(x)) for x in df['Offsetable total'])
        proceeds = sum(Decimal(str(x)) for x in df['Sell total'])
        quarantined = sum(Decimal(str(x)) for x in df['Quarantined total'])

        net_before = gains - losses
        exemption = Decimal('1270.00')
        taxable_after = max(Decimal('0'), net_before - exemption)

        return cls(
            total_disposals=len(df),
            gross_gains=gains,
            allowable_losses=losses,
            net_gain_before_exemption=net_before,
            taxable_gain_after_exemption=taxable_after,
            total_quarantined_deferred=quarantined,
            total_proceeds=proceeds,
            tax_due_estimated=taxable_after * Decimal('0.33')
        )

    @field_serializer(
        'gross_gains', 'allowable_losses', 'net_gain_before_exemption',
        'taxable_gain_after_exemption', 'total_quarantined_deferred',
        'total_proceeds', 'tax_due_estimated'
    )
    def serialize_decimal(self, d: Decimal) -> str:
        return str(d.quantize(Decimal('0.01'), rounding=ROUND_HALF_EVEN))


# In[26]:


ETF_TICKERS = [
    'EUN1'
]

ticker_transactions = {k: v for k, v in parse_transactions().items() if k not in ETF_TICKERS}
transaction_states = close_purchases(ticker_transactions)
executed_transactions = []
for v in transaction_states.values():
    if isinstance(v, UntouchedTransaction):
        continue
    for entry in v.history:
        executed_transactions.append(entry)

executed_transactions.sort(key=lambda e: e.sell_transaction.time)
reconciled_losses = reconcile_4_week_losses_for_tickers(ticker_transactions, executed_transactions)
df = build_cgt_report(executed_transactions, reconciled_losses)
pd.set_option('display.max_rows', None)
pd.set_option('display.max_columns', None)
# TaxResult.from_df(df)
df

# console.print([ex_tr for ex_tr in executed_transactions if ex_tr.buy_transaction.ticker == 'CRWV'])
# console.print(ticker_transactions['AMZN'])


# In[19]:


console.print(ticker_transactions['AMZN'])


# In[20]:


Decimal('4573.25') - Decimal('2650.53') - Decimal('1773.00')


# In[21]:


Decimal('6.87') + Decimal('3.97') + Decimal('2.66')


# In[22]:


Decimal('149.72') + Decimal('13.50')


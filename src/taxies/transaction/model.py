from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, List, Literal, Optional, Union

from pydantic import BaseModel, Field, ValidationError, computed_field, field_validator

class ActionType(StrEnum):
    BUY = 'Buy'
    SELL = 'Sell'

    def is_sell(self):
        return self == ActionType.SELL

    def is_purchase(self):
        return self == ActionType.BUY


class Transaction(BaseModel, frozen=True):
    action: ActionType
    time: datetime
    ticker: str
    name: str
    shares: Decimal
    price: Decimal
    fx_rate: Decimal
    fx_fee: Decimal = Decimal(0)
    finra_fee: Decimal = Decimal(0)
    stamp_duty_fee: Decimal = Decimal(0)
    transaction_fee: Decimal = Decimal(0)
    tax_withholding: Optional[Decimal] = None

    @computed_field
    @property
    def duties_paid(self) -> Decimal:
        return self.fx_fee + self.finra_fee + self.transaction_fee + self.stamp_duty_fee

    @computed_field
    @property
    def total(self) -> Decimal:
        gross = self.shares * self.price * self.fx_rate
        if self.action == ActionType.SELL:
            return gross - self.duties_paid
        return gross + self.duties_paid

    @property
    def gross_total(self) -> Decimal:
        return self.shares * self.price * self.fx_rate

    def price_for_shares(self, shares: Decimal) -> Decimal:
        return shares * self.total / self.shares

    def gross_price_for_shares(self, shares: Decimal) -> Decimal:
        return shares * self.price * self.fx_rate


class TaxMode(StrEnum):
    FIFO = 'FIFO'
    LIFO = 'LIFO'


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

class QuarantineEntry(BaseModel):
    buy_transaction: Transaction
    shares_consumed: Decimal

class ReconciledLoss(BaseModel):
    executed_transaction: ExecutedTransaction
    quarantine_history: List[QuarantineEntry]

    @property
    def loss_per_share(self) -> Decimal:
        # Total loss is usually negative in 'result', so we use abs()
        total_loss = abs(self.executed_transaction.result)
        return total_loss / self.executed_transaction.executed_shares

    @computed_field
    @property
    def quarantined_shares(self) -> Decimal:
        return sum((entry.shares_consumed for entry in self.quarantine_history), Decimal(0))

    @computed_field
    @property
    def quarantined_total(self) -> Decimal:
        return self.quarantined_shares * self.loss_per_share

    @computed_field
    @property
    def offsetable_shares(self) -> Decimal:
        return self.executed_transaction.executed_shares - self.quarantined_shares

    @computed_field
    @property
    def offsetable_total(self) -> Decimal:
        # This is the 'Allowable Loss' you can actually use now
        return self.offsetable_shares * self.loss_per_share

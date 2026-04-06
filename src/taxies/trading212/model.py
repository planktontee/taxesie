from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from functools import cache
import math
from typing import Any, Optional

import pandas as pd
from pydantic import BaseModel, Field, computed_field, field_validator, model_validator

from taxies.transaction.model import ActionType, Transaction
from taxies.utils.console import console

# TODO: split trading212 action types from baseline
class T212ActionType(StrEnum):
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
        return self in [T212ActionType.LIMIT_SELL, T212ActionType.MARKET_SELL]

    def is_purchase(self):
        return self in [T212ActionType.MARKET_BUY, T212ActionType.LIMIT_BUY]


# TODO: split trading212 transactions from baseline transactions
class T212Transaction(BaseModel, frozen=True):
    action: T212ActionType = Field(alias="Action")
    time: datetime = Field(alias="Time")
    ticker: str = Field(alias="Ticker")
    name: str = Field(alias="Name")
    shares: Decimal = Field(alias="NoOfShares")
    price: Decimal = Field(alias="PricePerShare")
    price_per_share_currency: str = Field(alias="CurrencyPricePerShare")
    fx_rate: Decimal = Field(alias="ExchangeRate")
    fx_fee: Decimal = Field(alias="CurrencyConversionFee", default=Decimal(0.0))
    finra_fee: Decimal = Field(alias="FinraFee", default=Decimal(0.0))
    stamp_duty_fee: Decimal = Field(alias="StampDutyReserveTax", default=Decimal(0.0))
    transaction_fee: Decimal = Field(alias="TransactionFee", default=Decimal(0.0))
    raw_target_fx_currency: Optional[str] = Field(alias="CurrencyConversionFeeCurrency", exclude=True)
    tax_withholding: Optional[Decimal] = Field(alias="WithholdingTax")
    raw_total: Decimal = Field(alias="Total", exclude=True)

    @field_validator('fx_rate', mode='after')
    @classmethod
    def transform_to_reciprocal(cls, v: float) -> Decimal:
        return Decimal('1') / Decimal(v)

    @field_validator('tax_withholding', mode='before')
    @classmethod
    def transform_nan(cls, v: Any) -> Optional[Any]:
        if pd.isna(v): return None
        return v

    @field_validator('fx_fee', 'finra_fee', 'transaction_fee', 'stamp_duty_fee', mode='before')
    @classmethod
    def normalize_to_zero(cls, v: Any) -> Decimal:
        if v is None or pd.isna(v): return Decimal(0.0)
        return Decimal(v)
    
    @field_validator('raw_target_fx_currency', mode='before')
    @classmethod
    def normalize_optional_str(cls, v: Any) -> Optional[str]:
        if v is None or pd.isna(v): return None
        return v

    @cache
    def to_domain(self) -> Transaction:
        """Translates T212 specific state to the Baseline Transaction."""
        if self.action.is_purchase():
            domain_action = ActionType.BUY
        elif self.action.is_sell():
            domain_action = ActionType.SELL
        else:
            console().print(f"Unexpected transaction type: {self.action}")
            assert(False)

        return Transaction(
            action=domain_action,
            time=self.time,
            ticker=self.ticker,
            name=self.name,
            shares=self.shares,
            price=self.price,
            fx_rate=self.fx_rate,
            fx_fee=self.fx_fee,
            finra_fee=self.finra_fee,
            stamp_duty_fee=self.stamp_duty_fee,
            transaction_fee=self.transaction_fee,
            tax_withholding=self.tax_withholding
        )

    @model_validator(mode='after')
    def audit_total(self) -> 'T212Transaction':
        domain_obj = self.to_domain()
        calculated = round(domain_obj.total, 2)
        reported = round(self.raw_total, 2)
        if not math.isclose(calculated, reported, abs_tol=0.05):
            raise ValueError(f"Audit failed: Calc {calculated} vs CSV {reported}")
        return self

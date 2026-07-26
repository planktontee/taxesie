
from datetime import datetime
from decimal import Decimal
from functools import cache
import math
from typing import Any

import pandas as pd
from pydantic import BaseModel, Field, field_validator, model_validator

from taxies.transaction.model import ActionType, Transaction

NAME_TO_TICKER = {
    'VIVANI MEDICAL INC': 'VANI',
    'ISHARES CORE EURO STOXX 50 UCITS ETF EUR DIST': 'EUN2',
    'BERKSHIRE HATHAWAY INC CLASS B': 'BRK.B',
    'ISHARES PHYSICAL GOLD ETC': 'IGLN',
    'VANGUARD US TREASURY 0-1Y BD UCITS ETF USD ACC': 'VDST',
    'COCA-COLA CO': 'KO',
    'ROLLS-ROYCE HOLDINGS PLC': 'RR'
}


class DegiroTransaction(BaseModel, frozen=True):
    action: ActionType
    time: datetime
    ticker: str
    name: str = Field(alias='Product')
    shares: Decimal
    price: Decimal
    price_per_share_currency: str = Field('PriceCurrency')
    fx_rate: Decimal = Field(alias='ExchangeRate')
    fx_fee: Decimal
    transaction_fee: Decimal
    raw_target_fx_currency: str = 'EUR'
    raw_total: Decimal = Field(alias='TotalEUR', exclude=True)

    @model_validator(mode='before')
    @classmethod
    def make_datetime(cls, data: Any) -> Any:
        assert(isinstance(data, dict))

        date_str = data['Date']
        time_str = data['Time']

        data['time'] = datetime.strptime(f"{date_str} {time_str}", "%d-%m-%Y %H:%M")
        return data

    @model_validator(mode='before')
    @classmethod
    def translate_ticker(cls, data: Any) -> Any:
        assert(isinstance(data, dict))
        data['ticker'] = NAME_TO_TICKER[data['Product']]
        return data

    @model_validator(mode='before')
    def fix_transaction_orientation(cls, data: Any) -> Any:
        assert(isinstance(data, dict))
        raw_shares = Decimal(data['Quantity'])
        shares = abs(raw_shares)
        price = abs(Decimal(data['Price']))

        data['action'] = ActionType.SELL if raw_shares < 0 else ActionType.BUY
        data['shares'] = shares
        data['price'] = price
        return data

    @model_validator(mode='before')
    def normalize_fees(cls, data: Any) -> Any:
        assert(isinstance(data, dict))
        data['fx_fee'] = abs(Decimal(data.get('AutoFXFee', '0')))
        data['transaction_fee'] = abs(Decimal(data.get('TransactionOr3rdPartyfees', '0')))
        return data

    @field_validator('transaction_fee', mode='before')
    @classmethod
    def normalize_to_zero(cls, v: Any) -> Decimal:
        if v is None or pd.isna(v): return Decimal('0')
        return Decimal(v)
    
    @field_validator('fx_rate', mode='before')
    @classmethod
    def normalize_to_one(cls, v: Any) -> Decimal:
        if v is None or pd.isna(v): return Decimal('1')
        return Decimal(v)

    @field_validator('raw_total', mode='before')
    @classmethod
    def normalize_negative(cls, v: Any) -> Decimal:
        if v is None or pd.isna(v): return Decimal('0')
        return abs(Decimal(v))
    
    @field_validator('fx_rate', mode='after')
    @classmethod
    def transform_to_reciprocal(cls, v: float) -> Decimal:
        return Decimal('1') / Decimal(v)

    @model_validator(mode='after')
    def audit_total(self) -> 'DegiroTransaction':
        domain_obj = self.to_domain()
        calculated = round(domain_obj.total, 2)
        reported = round(self.raw_total, 2)
        if not math.isclose(calculated, reported, abs_tol=0.05):
            raise ValueError(f"Audit failed: Calc {calculated} vs CSV {reported}")
        return self

    @cache
    def to_domain(self) -> Transaction:
        return Transaction(
            action=self.action,
            time=self.time,
            ticker=self.ticker,
            name=self.name,
            shares=self.shares,
            price=self.price,
            fx_rate=self.fx_rate,
            fx_fee=self.fx_fee,
            finra_fee=Decimal('0'),
            stamp_duty_fee=Decimal('0'),
            transaction_fee=self.transaction_fee,
            tax_withholding=Decimal('0')
        )
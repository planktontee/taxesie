
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, Field

from taxies.transaction.model import ActionType, Transaction


NAME_TO_TICKER = {
    'VIVANI MEDICAL INC': 'VANI',
    'ISHARES CORE EURO STOXX 50 UCITS ETF EUR DIST': 'EUN2',
    'BERKSHIRE HATHAWAY INC CLASS B': 'BRK.B',
    'ISHARES PHYSICAL GOLD ETC': 'IGLN',
    'ANGUARD US TREASURY 0-1Y BD UCITS ETF USD ACC': 'VDST',
    'COCA-COLA CO': 'KO',
    'ROLLS-ROYCE HOLDINGS PLC': 'RR'
}




class DegiroTransaction(BaseModel, frozen=True):
    action: ActionType
    time: datetime
    ticker: str
    name: str = Field(alias='Product')
    shares: Decimal = Field(alias='Quantity')
    price: Decimal = Field(alias='Price')
    price_per_share_currency: str = Field('PriceCurrency')
    fx_rate: Decimal = Field(alias='ExchangeRate')
    fx_fee: Decimal = Field(alias='AutoFXFee', default=Decimal(0.0))
    transaction_fee: Decimal = Field(alias='TransactionOr3rdPartyfees', default=Decimal(0.0))
    raw_target_fx_currency: str = 'EUR'
    raw_total: Decimal = Field(alias='Total', exclude=True)

    def to_domain(self) -> Transaction: ...
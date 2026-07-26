
import pathlib
from typing import List

import pandas as pd

from taxies.traderepublic.model import TradeRepublicTransaction
from taxies.transaction.model import Transaction


TR_REPORT_COLUMN_RENAMES = {
    'Ticker': 'ticker',
    'ISIN - Valor - Name': 'Product',
    'Transaction Date': 'Date',
    'Exchange Rate': 'ExchangeRate',
    'Amount of Holding': 'Quantity',
    'Market Value (EUR)': 'MarketValue', 
    'Net Amount (EUR)': 'TotalEUR',
}


def parse_transactions(path: pathlib.Path) -> List[Transaction]:
    transaction_files = [f for f in path.iterdir() if f.is_file() and f.suffix == '.csv']
    transactions: List[TradeRepublicTransaction] = []
    
    for f_path in transaction_files:
        csv = pd.read_csv(f_path, dtype=str)
        csv.columns = csv.columns.str.strip()
        csv = csv.rename(columns=TR_REPORT_COLUMN_RENAMES)
        
        for row in csv.itertuples(index=False):
            row_dict = row._asdict()
            try:
                transactions.append(TradeRepublicTransaction(**row_dict))
            except Exception as e:
                print(f"Failed to parse row: {row_dict}")
                raise e

    return [tr.to_domain() for tr in transactions]
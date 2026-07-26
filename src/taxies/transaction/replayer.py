from collections import defaultdict
from decimal import Decimal
from functools import cached_property
from typing import Dict, List, Optional

from pydantic import BaseModel

from taxies.transaction.execute import close_purchases
from taxies.transaction.model import ExecutedTransaction, ReconciledLoss, Transaction, UntouchedTransaction
from taxies.transaction.quarantine import reconcile_4_week_losses_for_tickers


EXIT_TAX_TICKERS = [
    'EUN1',
    'EUN2',
    'VDST',
    'VUSA',
    'VUSD',
    'FLXB',
    'MSE',
    'PMEU',
    'PR1Y',
    'SPGB 1.85 07/35',
    'SPGB 3.45 07/66',
    'EU 2.625 02/48',
    'GGB 1.875 01/52',
]


def cluster_transactions_per_ticker(
    transactions: List[Transaction],
) -> Dict[str, List[Transaction]]:
    ticker_transactions = defaultdict(list)
    for tr in transactions:
        ticker_transactions[tr.ticker].append(tr)
    
    return ticker_transactions


class NoExecutedTransactionsError(Exception): ...


class Replayer:
    def __init__(self, transactions: List[Transaction]):
        self.transactions = sorted(transactions, key=lambda tr: tr.time)
        ticker_transactions = cluster_transactions_per_ticker(
            transactions=self.transactions,
        )
        self.ticker_transactions = {k: v for k, v in ticker_transactions.items() if k not in EXIT_TAX_TICKERS}
        self.exit_tax_ticker_transactions = {k: v for k, v in ticker_transactions.items() if k in EXIT_TAX_TICKERS}
    
    def __execute_transactions(
        self,
        ticker_transactions: Dict[str, List[Transaction]],
        is_fifo_only: bool = False,
    ) -> List[ExecutedTransaction]:
        executed_trs = []
        transaction_states = close_purchases(ticker_transactions=ticker_transactions, is_fifo_only=is_fifo_only)
        
        for v in transaction_states.values():
            if isinstance(v, UntouchedTransaction):
                # We shouldn't tag from the defaultdict
                assert(False)
            for entry in v.history:
                executed_trs.append(entry)

        executed_trs.sort(key=lambda e: e.sell_transaction.time)
        return executed_trs
    
    @cached_property
    def executed_exit_tax_transactions(self) -> List[ExecutedTransaction]:
        return self.__execute_transactions(ticker_transactions=self.exit_tax_ticker_transactions, is_fifo_only=True)

    @cached_property
    def executed_transactions(self) -> List[ExecutedTransaction]:
        return self.__execute_transactions(ticker_transactions=self.ticker_transactions, is_fifo_only=False)

    @cached_property
    def reconciled_transactions(self) -> Dict[ExecutedTransaction, ReconciledLoss]:
        return reconcile_4_week_losses_for_tickers(
            ticker_transactions=self.ticker_transactions,
            executed_transactions=self.executed_transactions,
        )

    def get_reconciled_loss(self, executed_transaction: ExecutedTransaction) -> Optional[ReconciledLoss]:
        return self.reconciled_transactions.get(executed_transaction)

    @cached_property
    def inherited_loss_offset_map(self) -> Dict[Transaction, Decimal]:
        inherited_loss_map: Dict[Transaction, Decimal] = defaultdict(lambda: Decimal(0))
        for reconciled in self.reconciled_transactions.values():
            loss_per_share = reconciled.loss_per_share
            for q_entry in reconciled.quarantine_history:
                buy_tr = q_entry.buy_transaction
                inherited_loss_map[buy_tr] += q_entry.shares_consumed * loss_per_share
        return inherited_loss_map

    def get_washup_loss_offset(self, buy_transaction: Transaction) -> Decimal:
        return self.inherited_loss_offset_map[buy_transaction]


def years_range_for_transactions(executed_transactions: List[ExecutedTransaction]) -> range:
    return range(
        executed_transactions[0].sell_transaction.time.year,
        executed_transactions[-1].sell_transaction.time.year + 1
    )

import { useCallback, useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { AlertCircle, RefreshCw } from "lucide-react";
import { apiRequest } from "../api/client";
import DataTable from "../components/DataTable";
import BalanceSheetPanel from "../components/reports/BalanceSheetPanel";
import GstCompliancePanel from "../components/reports/GstCompliancePanel";
import CustomerLedgerPanel from "../components/ledgers/CustomerLedgerPanel";
import SupplierLedgerPanel from "../components/ledgers/SupplierLedgerPanel";
import CashBankWorkspace from "../components/cash_bank/CashBankWorkspace";
import { formatPrice, formatQuantity } from "../utils/formatters";

export default function ReportsPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const initialTab = searchParams.get("tab");
  const validTabs = new Set([
    "trial_balance",
    "balance_sheet",
    "gst",
    "inventory_val",
    "grn_register",
    "customer_ledger",
    "supplier_ledger",
    "cash_bank",
  ]);
  const [tab, setTab] = useState(
    validTabs.has(initialTab) ? initialTab : "trial_balance"
  );
  const [accounts, setAccounts] = useState([]);
  const [products, setProducts] = useState([]);
  const [grns, setGrns] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const loadReports = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const [accRes, prodRes, grnRes] = await Promise.all([
        apiRequest("/api/accounting/accounts"),
        apiRequest("/api/inventory/products", { params: { page: 1, page_size: 100 } }),
        apiRequest("/api/purchasing/grns", { params: { page: 1, page_size: 50 } }),
      ]);
      setAccounts(accRes || []);
      setProducts(prodRes?.items || []);
      setGrns(grnRes?.items || []);
    } catch (err) {
      setError(err.message || "Unable to load live report data.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadReports();
  }, [loadReports]);

  useEffect(() => {
    const qp = searchParams.get("tab");
    if (qp && validTabs.has(qp)) {
      setTab(qp);
    }
  }, [searchParams]);

  const handleSelectTab = (nextTab) => {
    setTab(nextTab);
    setSearchParams(nextTab === "trial_balance" ? {} : { tab: nextTab }, { replace: true });
  };

  return (
    <>
      <div className="page-header-row">
        <div>
          <h1 className="page-title">Reports</h1>
          <div className="page-breadcrumb">Adinath Agro Service / Reports</div>
          <p className="page-subtitle">
            Live PostgreSQL financial trial balance, customer &amp; supplier ledgers, inventory WAC valuation, and receipt registers
          </p>
        </div>

        <button type="button" className="btn btn-secondary" onClick={loadReports} disabled={loading}>
          <RefreshCw size={15} /> Refresh
        </button>
      </div>

      <div className="tab-strip">
        <button
          type="button"
          className={`tab-btn${tab === "trial_balance" ? " active" : ""}`}
          onClick={() => handleSelectTab("trial_balance")}
        >
          Trial Balance
        </button>
        <button
          type="button"
          className={`tab-btn${tab === "balance_sheet" ? " active" : ""}`}
          onClick={() => handleSelectTab("balance_sheet")}
        >
          Balance Sheet
        </button>
        <button
          type="button"
          className={`tab-btn${tab === "gst" ? " active" : ""}`}
          onClick={() => handleSelectTab("gst")}
        >
          GST &amp; Returns
        </button>
        <button
          type="button"
          className={`tab-btn${tab === "customer_ledger" ? " active" : ""}`}
          onClick={() => handleSelectTab("customer_ledger")}
        >
          Customer Ledger
        </button>
        <button
          type="button"
          className={`tab-btn${tab === "supplier_ledger" ? " active" : ""}`}
          onClick={() => handleSelectTab("supplier_ledger")}
        >
          Supplier Ledger
        </button>
        <button
          type="button"
          className={`tab-btn${tab === "cash_bank" ? " active" : ""}`}
          onClick={() => handleSelectTab("cash_bank")}
        >
          Cash, UPI &amp; Bank
        </button>
        <button
          type="button"
          className={`tab-btn${tab === "inventory_val" ? " active" : ""}`}
          onClick={() => handleSelectTab("inventory_val")}
        >
          Inventory Valuation
        </button>
        <button
          type="button"
          className={`tab-btn${tab === "grn_register" ? " active" : ""}`}
          onClick={() => handleSelectTab("grn_register")}
        >
          Goods Receipt Register
        </button>
      </div>

      {error && (
        <div className="alert alert-error">
          <AlertCircle size={16} />
          <span>{error}</span>
        </div>
      )}

      {tab === "customer_ledger" && <CustomerLedgerPanel />}

      {tab === "supplier_ledger" && <SupplierLedgerPanel />}

      {tab === "cash_bank" && <CashBankWorkspace />}

      {tab === "balance_sheet" && <BalanceSheetPanel />}

      {tab === "gst" && <GstCompliancePanel />}

      {tab === "trial_balance" && (
        <div className="card">
          <div className="card-header">
            <h2 className="card-title">General Ledger Trial Balance</h2>
          </div>
          <DataTable
            columns={[
              { key: "code", label: "Code", cellClassName: "num", render: (a) => <strong>{a.code}</strong> },
              { key: "name", label: "Account", render: (a) => a.name },
              { key: "type", label: "Type", render: (a) => a.account_type },
              {
                key: "debit",
                label: "Total Debit (₹)",
                headerClassName: "text-right",
                cellClassName: "text-right num",
                render: (a) => formatPrice(a.total_debit),
              },
              {
                key: "credit",
                label: "Total Credit (₹)",
                headerClassName: "text-right",
                cellClassName: "text-right num",
                render: (a) => formatPrice(a.total_credit),
              },
              {
                key: "net",
                label: "Net Balance (₹)",
                headerClassName: "text-right",
                cellClassName: "text-right num",
                render: (a) => <strong>{formatPrice(a.net_balance)}</strong>,
              },
            ]}
            rows={accounts}
            rowKey={(a) => a.id}
            loading={loading}
          />
        </div>
      )}

      {tab === "inventory_val" && (
        <div className="card">
          <div className="card-header">
            <h2 className="card-title">Inventory WAC Valuation Report</h2>
          </div>
          <DataTable
            columns={[
              { key: "sku", label: "SKU", cellClassName: "num", render: (p) => p.sku },
              { key: "name", label: "Product", render: (p) => p.name },
              { key: "uom", label: "Unit", render: (p) => p.base_uom },
              {
                key: "qty",
                label: "Qty on Hand",
                headerClassName: "text-right",
                cellClassName: "text-right num",
                render: (p) => formatQuantity(p.quantity_on_hand),
              },
              {
                key: "wac",
                label: "WAC (₹)",
                headerClassName: "text-right",
                cellClassName: "text-right num",
                render: (p) => formatPrice(p.weighted_avg_cost),
              },
              {
                key: "val",
                label: "Total Value (₹)",
                headerClassName: "text-right",
                cellClassName: "text-right num",
                render: (p) => <strong>{formatPrice(p.total_inventory_value)}</strong>,
              },
            ]}
            rows={products}
            rowKey={(p) => p.id}
            loading={loading}
            emptyMessage="No products in inventory yet."
          />
        </div>
      )}

      {tab === "grn_register" && (
        <div className="card">
          <div className="card-header">
            <h2 className="card-title">Posted Goods Receipt Register</h2>
          </div>
          <DataTable
            columns={[
              { key: "grn", label: "GRN No.", cellClassName: "num", render: (g) => <strong>{g.grn_number}</strong> },
              { key: "po", label: "PO No.", cellClassName: "num", render: (g) => g.po_number },
              { key: "sup", label: "Supplier", render: (g) => g.supplier_name },
              { key: "date", label: "Receipt Date", render: (g) => g.receipt_date },
              { key: "je", label: "Journal", cellClassName: "num", render: (g) => g.journal_entry_number || "—" },
              {
                key: "val",
                label: "Value (₹)",
                headerClassName: "text-right",
                cellClassName: "text-right num",
                render: (g) => formatPrice(g.total_received_value),
              },
            ]}
            rows={grns}
            rowKey={(g) => g.id}
            loading={loading}
            emptyMessage="No posted Goods Receipt Notes yet."
          />
        </div>
      )}
    </>
  );
}

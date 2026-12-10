import { useCallback, useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  AlertCircle,
  Banknote,
  CheckCircle2,
  Edit2,
  Eye,
  FileText,
  History,
  Loader2,
  PackageCheck,
  Plus,
  Printer,
  RotateCcw,
  Search,
  Trash2,
  Undo2,
  UserPlus,
} from "lucide-react";
import { apiRequest } from "../api/client";
import ConfirmDialog from "../components/ConfirmDialog";
import DataTable from "../components/DataTable";
import CustomerHistoryModal from "../components/billing/CustomerHistoryModal";
import CustomerModal from "../components/billing/CustomerModal";
import DeliveryModal from "../components/billing/DeliveryModal";
import InvoicePrintModal from "../components/billing/InvoicePrintModal";
import ReceiptPaymentModal from "../components/billing/ReceiptPaymentModal";
import RefundSettlementModal from "../components/billing/RefundSettlementModal";
import SalesReturnDetailModal from "../components/billing/SalesReturnDetailModal";
import SalesReturnModal from "../components/billing/SalesReturnModal";
import CustomerLedgerPanel from "../components/ledgers/CustomerLedgerPanel";
import { useAuth } from "../context/AuthContext";
import { computeInvoicePreview, determineSupplyType } from "../utils/billingCalc";
import { formatCurrency, formatPrice, formatQuantity } from "../utils/formatters";

const PAYMENT_BADGES = {
  UNPAID: "badge-danger",
  PARTIAL: "badge-warn",
  PAID: "badge-success",
  REVERSED: "badge-neutral",
};

const DELIVERY_BADGES = {
  NOT_DELIVERED: "badge-neutral",
  PARTIALLY_DELIVERED: "badge-warn",
  DELIVERED: "badge-success",
};

const RETURN_STATUS_BADGES = {
  DRAFT: "badge-neutral",
  POSTED: "badge-info",
  REVERSED: "badge-danger",
};

const REFUND_STATUS_BADGES = {
  UNSETTLED: "badge-danger",
  PARTIAL: "badge-warn",
  SETTLED: "badge-success",
  REVERSED: "badge-neutral",
};

export default function BillingPage() {
  const navigate = useNavigate();
  const { user } = useAuth();
  const hasPerm = useCallback(
    (perm) => {
      if (!user) return false;
      const roles = user.roles || [];
      if (roles.includes("owner") || roles.includes("admin")) return true;
      return (user.permissions || []).includes(perm);
    },
    [user]
  );

  const canOverridePrice = hasPerm("billing:override_price");
  const canOverrideDiscount = hasPerm("billing:override_discount");
  const canOverrideCredit = hasPerm("billing:override_credit");
  const canConfirmSettlement = hasPerm("billing:confirm_settlement");
  const canReverse = hasPerm("billing:reverse");
  const canCreateReturn = hasPerm("billing:return_create");
  const canPostReturn = hasPerm("billing:return_post");
  const canRefund = hasPerm("billing:refund");

  const [tab, setTab] = useState("new_invoice");
  const [error, setError] = useState("");
  const [successMsg, setSuccessMsg] = useState("");
  const [shopSettings, setShopSettings] = useState(null);

  // Customer master directory & selector list
  const [allCustomers, setAllCustomers] = useState([]);
  const [custSearch, setCustSearch] = useState("");
  const [custCategory, setCustCategory] = useState("");
  const [custPage, setCustPage] = useState(1);
  const [customers, setCustomers] = useState([]);
  const [custTotal, setCustTotal] = useState(0);
  const [custLoading, setCustLoading] = useState(false);
  const [customerModalOpen, setCustomerModalOpen] = useState(false);
  const [editingCustomer, setEditingCustomer] = useState(null);
  const [historyCustomerId, setHistoryCustomerId] = useState(null);

  // Invoice builder state
  const [editingDraftId, setEditingDraftId] = useState(null);
  const [selectedCustomerId, setSelectedCustomerId] = useState("");
  const [invoiceDate, setInvoiceDate] = useState(new Date().toISOString().slice(0, 10));
  const [dueDate, setDueDate] = useState("");
  const [posStateCode, setPosStateCode] = useState("");
  const [invoiceDiscount, setInvoiceDiscount] = useState("0.00");
  const [applyRoundOff, setApplyRoundOff] = useState(true);
  const [overrideCredit, setOverrideCredit] = useState(false);
  const [notes, setNotes] = useState("");
  const [draftItems, setDraftItems] = useState([]);

  // Add item search row
  const [productQuery, setProductQuery] = useState("");
  const [productCatalog, setProductCatalog] = useState([]);
  const [selectedProductId, setSelectedProductId] = useState("");
  const [lineUom, setLineUom] = useState("");
  const [lineQty, setLineQty] = useState("1");
  const [linePrice, setLinePrice] = useState("");
  const [lineDisc, setLineDisc] = useState("0.00");

  // Optional immediate payment during post
  const [collectOnPost, setCollectOnPost] = useState(false);
  const [payMode, setPayMode] = useState("CASH");
  const [payAmount, setPayAmount] = useState("");
  const [payRef, setPayRef] = useState("");
  const [savingInvoice, setSavingInvoice] = useState(false);

  // Invoice Register state
  const [invSearch, setInvSearch] = useState("");
  const [invCustomerFilter, setInvCustomerFilter] = useState("");
  const [invPayStatus, setInvPayStatus] = useState("");
  const [invDelStatus, setInvDelStatus] = useState("");
  const [invFinStatus, setInvFinStatus] = useState("");
  const [invFromDate, setInvFromDate] = useState("");
  const [invToDate, setInvToDate] = useState("");
  const [invPage, setInvPage] = useState(1);
  const [invoices, setInvoices] = useState([]);
  const [invTotal, setInvTotal] = useState(0);
  const [invLoading, setInvLoading] = useState(false);

  // Receipts tab state
  const [recModeFilter, setRecModeFilter] = useState("");
  const [recStatusFilter, setRecStatusFilter] = useState("");
  const [recPage, setRecPage] = useState(1);
  const [receipts, setReceipts] = useState([]);
  const [recTotal, setRecTotal] = useState(0);
  const [recLoading, setRecLoading] = useState(false);

  // Sales Returns tab state
  const [retSearch, setRetSearch] = useState("");
  const [retCustomerFilter, setRetCustomerFilter] = useState("");
  const [retStatusFilter, setRetStatusFilter] = useState("");
  const [retRefundFilter, setRetRefundFilter] = useState("");
  const [retFromDate, setRetFromDate] = useState("");
  const [retToDate, setRetToDate] = useState("");
  const [retPage, setRetPage] = useState(1);
  const [salesReturns, setSalesReturns] = useState([]);
  const [retTotal, setRetTotal] = useState(0);
  const [retLoading, setRetLoading] = useState(false);
  const [returnModalOpen, setReturnModalOpen] = useState(false);
  const [returnSourceInvoiceId, setReturnSourceInvoiceId] = useState(null);
  const [detailReturn, setDetailReturn] = useState(null);
  const [refundReturn, setRefundReturn] = useState(null);
  const [reverseReturnTarget, setReverseReturnTarget] = useState(null);
  const [reversingReturn, setReversingReturn] = useState(false);

  // Modals
  const [deliveryInvoice, setDeliveryInvoice] = useState(null);
  const [paymentInvoice, setPaymentInvoice] = useState(null);
  const [printInvoiceId, setPrintInvoiceId] = useState(null);
  const [reverseTarget, setReverseTarget] = useState(null);
  const [reversing, setReversing] = useState(false);

  const loadMasterContext = useCallback(async () => {
    try {
      const [shopRes, custRes, prodRes] = await Promise.all([
        apiRequest("/api/billing/shop-settings"),
        apiRequest("/api/billing/customers", { params: { is_active: true, page_size: 100 } }),
        apiRequest("/api/billing/products", { params: { limit: 100 } }),
      ]);
      setShopSettings(shopRes);
      setApplyRoundOff(Boolean(shopRes?.enable_round_off ?? true));
      const custItems = custRes?.items || [];
      setAllCustomers(custItems);
      setProductCatalog(prodRes || []);
      if (custItems.length && !selectedCustomerId) {
        setSelectedCustomerId(custItems[0].id);
      }
      if ((prodRes || []).length && !selectedProductId) {
        const first = prodRes[0];
        setSelectedProductId(first.id);
        setLineUom(first.default_sales_uom || first.base_uom);
        const opt = (first.uom_options || []).find(
          (u) => u.uom_name.toLowerCase() === (first.default_sales_uom || first.base_uom).toLowerCase()
        );
        const factor = Number(opt?.factor_to_base || 1);
        setLinePrice((Number(first.default_sale_price || 0) * factor).toFixed(2));
      }
    } catch {
      // Errors surfaced when tab fetches run
    }
  }, [selectedCustomerId, selectedProductId]);

  const loadProductsBySearch = useCallback(async (qText) => {
    try {
      const list = await apiRequest("/api/billing/products", {
        params: { q: qText?.trim() || undefined, limit: 60 },
      });
      setProductCatalog(list || []);
    } catch {
      // ignore transient typeahead errors
    }
  }, []);

  const loadInvoices = useCallback(async () => {
    setInvLoading(true);
    try {
      const data = await apiRequest("/api/billing/invoices", {
        params: {
          q: invSearch.trim() || undefined,
          customer_id: invCustomerFilter || undefined,
          payment_status: invPayStatus || undefined,
          delivery_status: invDelStatus || undefined,
          financial_status: invFinStatus || undefined,
          from_date: invFromDate || undefined,
          to_date: invToDate || undefined,
          page: invPage,
          page_size: 15,
        },
      });
      setInvoices(data?.items || []);
      setInvTotal(data?.total || 0);
    } catch (err) {
      setError(err.message || "Failed to load invoice register.");
    } finally {
      setInvLoading(false);
    }
  }, [invCustomerFilter, invDelStatus, invFinStatus, invFromDate, invPage, invPayStatus, invSearch, invToDate]);

  const loadCustomers = useCallback(async () => {
    setCustLoading(true);
    try {
      const data = await apiRequest("/api/billing/customers", {
        params: {
          q: custSearch.trim() || undefined,
          category: custCategory || undefined,
          page: custPage,
          page_size: 15,
        },
      });
      setCustomers(data?.items || []);
      setCustTotal(data?.total || 0);
    } catch (err) {
      setError(err.message || "Failed to load customers.");
    } finally {
      setCustLoading(false);
    }
  }, [custCategory, custPage, custSearch]);

  const loadReceipts = useCallback(async () => {
    setRecLoading(true);
    try {
      const data = await apiRequest("/api/billing/receipts", {
        params: {
          payment_mode: recModeFilter || undefined,
          settlement_status: recStatusFilter || undefined,
          page: recPage,
          page_size: 15,
        },
      });
      setReceipts(data?.items || []);
      setRecTotal(data?.total || 0);
    } catch (err) {
      setError(err.message || "Failed to load customer receipts.");
    } finally {
      setRecLoading(false);
    }
  }, [recModeFilter, recPage, recStatusFilter]);

  const loadSalesReturns = useCallback(async () => {
    setRetLoading(true);
    try {
      const data = await apiRequest("/api/billing/returns", {
        params: {
          q: retSearch.trim() || undefined,
          customer_id: retCustomerFilter || undefined,
          status: retStatusFilter || undefined,
          refund_status: retRefundFilter || undefined,
          from_date: retFromDate || undefined,
          to_date: retToDate || undefined,
          page: retPage,
          page_size: 15,
        },
      });
      setSalesReturns(data?.items || []);
      setRetTotal(data?.total || 0);
    } catch (err) {
      setError(err.message || "Failed to load sales returns.");
    } finally {
      setRetLoading(false);
    }
  }, [retCustomerFilter, retFromDate, retPage, retRefundFilter, retSearch, retStatusFilter, retToDate]);

  useEffect(() => {
    loadMasterContext();
    loadInvoices();
    loadCustomers();
    loadReceipts();
    loadSalesReturns();
  }, [loadMasterContext, loadInvoices, loadCustomers, loadReceipts, loadSalesReturns]);

  const selectedCustomer = useMemo(
    () => allCustomers.find((c) => c.id === selectedCustomerId) || null,
    [allCustomers, selectedCustomerId]
  );

  const selectedProduct = useMemo(
    () => productCatalog.find((p) => p.id === selectedProductId) || null,
    [productCatalog, selectedProductId]
  );

  const supplyType = determineSupplyType(
    shopSettings?.state_code || "",
    selectedCustomer?.state_code || "",
    posStateCode
  );

  const preview = useMemo(
    () =>
      computeInvoicePreview({
        items: draftItems,
        invoiceDiscountAmount: invoiceDiscount,
        supplyType,
        applyRoundOff,
      }),
    [applyRoundOff, draftItems, invoiceDiscount, supplyType]
  );

  const creditExceeded = Boolean(
    selectedCustomer &&
    Number(selectedCustomer.credit_limit) > 0 &&
    Number(selectedCustomer.outstanding_balance || 0) + preview.grandTotal >
    Number(selectedCustomer.credit_limit)
  );

  function handleSelectProductChange(productId) {
    setSelectedProductId(productId);
    const prod = productCatalog.find((p) => p.id === productId);
    if (!prod) return;
    const defUom = prod.default_sales_uom || prod.base_uom;
    setLineUom(defUom);
    const opt = (prod.uom_options || []).find(
      (u) => u.uom_name.toLowerCase() === defUom.toLowerCase()
    );
    const factor = Number(opt?.factor_to_base || 1);
    setLinePrice((Number(prod.default_sale_price || 0) * factor).toFixed(2));
    setLineQty("1");
    setLineDisc("0.00");
  }

  function handleLineUomChange(uomName) {
    setLineUom(uomName);
    if (!selectedProduct) return;
    const opt = (selectedProduct.uom_options || []).find(
      (u) => u.uom_name.toLowerCase() === uomName.toLowerCase()
    );
    const factor = Number(opt?.factor_to_base || 1);
    setLinePrice((Number(selectedProduct.default_sale_price || 0) * factor).toFixed(2));
  }

  function handleAddLineItem() {
    setError("");
    if (!selectedProduct) {
      setError("Select a product to add to the invoice.");
      return;
    }
    const qty = Number(lineQty || 0);
    const price = Number(linePrice || 0);
    const disc = Number(lineDisc || 0);
    if (qty <= 0) {
      setError("Quantity must be greater than zero.");
      return;
    }
    if (price < 0 || disc < 0 || disc > qty * price) {
      setError("Check unit price and discount amount.");
      return;
    }
    setDraftItems((prev) => [
      ...prev,
      {
        key: `${selectedProduct.id}-${Date.now()}-${Math.random()}`,
        product_id: selectedProduct.id,
        sku: selectedProduct.sku,
        name: selectedProduct.name,
        hsn: selectedProduct.hsn_sac_code,
        entered_uom: lineUom || selectedProduct.base_uom,
        quantity: qty,
        unit_price: price,
        discount_amount: disc,
        gst_rate: Number(selectedProduct.gst_rate || 0),
        is_tax_inclusive: Boolean(selectedProduct.is_tax_inclusive),
      },
    ]);
    setLineQty("1");
    setLineDisc("0.00");
  }

  function resetInvoiceBuilder() {
    setEditingDraftId(null);
    setDueDate("");
    setPosStateCode("");
    setInvoiceDiscount("0.00");
    setOverrideCredit(false);
    setNotes("");
    setDraftItems([]);
    setCollectOnPost(false);
    setPayMode("CASH");
    setPayAmount("");
    setPayRef("");
  }

  function loadDraftIntoBuilder(inv) {
    setEditingDraftId(inv.id);
    setSelectedCustomerId(inv.customer_id);
    setInvoiceDate(inv.invoice_date);
    setDueDate(inv.due_date || "");
    setPosStateCode(inv.place_of_supply_state_code || "");
    setInvoiceDiscount(String(inv.invoice_discount_amount ?? "0.00"));
    setNotes(inv.notes || "");
    setDraftItems(
      (inv.items || []).map((it) => ({
        key: it.id,
        product_id: it.product_id,
        sku: it.product_sku_snapshot,
        name: it.product_name_snapshot,
        hsn: it.hsn_sac_code_snapshot,
        entered_uom: it.entered_uom,
        quantity: Number(it.quantity),
        unit_price: Number(it.unit_price),
        discount_amount: Number(it.discount_amount),
        gst_rate: Number(it.gst_rate),
        is_tax_inclusive: Boolean(it.is_tax_inclusive),
      }))
    );
    setTab("new_invoice");
  }

  async function saveOrPostInvoice({ postImmediately, openPrint = false }) {
    setError("");
    setSuccessMsg("");
    if (!selectedCustomerId) {
      setError("Select or create a customer before saving the invoice.");
      return;
    }
    if (!draftItems.length) {
      setError("Add at least one product item to the invoice.");
      return;
    }

    setSavingInvoice(true);
    try {
      let savedInvoice;
      const itemsPayload = draftItems.map((it) => ({
        product_id: it.product_id,
        entered_uom: it.entered_uom,
        quantity: String(it.quantity),
        unit_price: String(Number(it.unit_price).toFixed(4)),
        discount_amount: String(Number(it.discount_amount || 0).toFixed(2)),
        gst_rate: String(Number(it.gst_rate || 0).toFixed(2)),
        is_tax_inclusive: Boolean(it.is_tax_inclusive),
      }));

      if (editingDraftId) {
        savedInvoice = await apiRequest(`/api/billing/invoices/${editingDraftId}`, {
          method: "PATCH",
          body: {
            due_date: dueDate || null,
            place_of_supply_state_code: posStateCode.trim() || null,
            invoice_discount_amount: Number(invoiceDiscount || 0).toFixed(2),
            apply_round_off: applyRoundOff,
            notes: notes.trim() || null,
            items: itemsPayload,
          },
        });
        if (postImmediately) {
          const postIdem =
            typeof crypto !== "undefined" && crypto.randomUUID
              ? `post-${crypto.randomUUID()}`
              : `post-${Date.now()}`;
          savedInvoice = await apiRequest(`/api/billing/invoices/${editingDraftId}/post`, {
            method: "POST",
            headers: { "Idempotency-Key": postIdem },
            body: { override_credit_limit: overrideCredit, idempotency_key: postIdem },
          });
        }
      } else {
        const invIdem =
          typeof crypto !== "undefined" && crypto.randomUUID
            ? `inv-${crypto.randomUUID()}`
            : `inv-${Date.now()}`;
        savedInvoice = await apiRequest("/api/billing/invoices", {
          method: "POST",
          headers: { "Idempotency-Key": invIdem },
          body: {
            customer_id: selectedCustomerId,
            invoice_date: invoiceDate,
            due_date: dueDate || null,
            place_of_supply_state_code: posStateCode.trim() || null,
            invoice_discount_amount: Number(invoiceDiscount || 0).toFixed(2),
            apply_round_off: applyRoundOff,
            override_credit_limit: overrideCredit,
            post_immediately: postImmediately,
            idempotency_key: invIdem,
            notes: notes.trim() || null,
            items: itemsPayload,
          },
        });
      }

      if (postImmediately && collectOnPost && Number(payAmount || 0) > 0) {
        const payAmtNum = Number(payAmount);
        const recIdem =
          typeof crypto !== "undefined" && crypto.randomUUID
            ? `rec-${crypto.randomUUID()}`
            : `rec-${Date.now()}`;
        await apiRequest("/api/billing/receipts", {
          method: "POST",
          headers: { "Idempotency-Key": recIdem },
          body: {
            customer_id: savedInvoice.customer_id,
            receipt_date: invoiceDate,
            payment_mode: payMode,
            reference_number: payRef.trim() || null,
            total_amount: payAmtNum.toFixed(2),
            idempotency_key: recIdem,
            allocations: [
              {
                invoice_id: savedInvoice.id,
                allocated_amount: Math.min(payAmtNum, Number(savedInvoice.grand_total)).toFixed(2),
              },
            ],
          },
        });
      }

      setSuccessMsg(
        postImmediately
          ? `Posted invoice ${savedInvoice.invoice_number} (Grand Total: ${formatCurrency(
            savedInvoice.grand_total
          )}).`
          : `Saved draft invoice ${savedInvoice.invoice_number}.`
      );
      resetInvoiceBuilder();
      await Promise.all([loadInvoices(), loadCustomers(), loadReceipts(), loadMasterContext()]);
      if (openPrint) {
        setPrintInvoiceId(savedInvoice.id);
      } else {
        setTab("register");
      }
    } catch (err) {
      setError(err.message || "Unable to save invoice.");
    } finally {
      setSavingInvoice(false);
    }
  }

  async function handleQuickPostDraft(inv) {
    setError("");
    setSuccessMsg("");
    try {
      const idemKey =
        typeof crypto !== "undefined" && crypto.randomUUID
          ? `post-${crypto.randomUUID()}`
          : `post-${Date.now()}`;
      const posted = await apiRequest(`/api/billing/invoices/${inv.id}/post`, {
        method: "POST",
        headers: { "Idempotency-Key": idemKey },
        body: { override_credit_limit: false, idempotency_key: idemKey },
      });
      setSuccessMsg(`Posted invoice ${posted.invoice_number}.`);
      await Promise.all([loadInvoices(), loadCustomers()]);
    } catch (err) {
      setError(err.message || "Unable to post invoice.");
    }
  }

  async function handleConfirmSettlement(rec) {
    setError("");
    setSuccessMsg("");
    try {
      const confirmed = await apiRequest(`/api/billing/receipts/${rec.id}/confirm`, {
        method: "POST",
      });
      setSuccessMsg(`Confirmed settlement for ${confirmed.receipt_number}.`);
      await Promise.all([loadReceipts(), loadInvoices(), loadCustomers()]);
    } catch (err) {
      setError(err.message || "Unable to confirm receipt settlement.");
    }
  }

  async function handleReverseInvoice(reason) {
    if (!reverseTarget) return;
    setReversing(true);
    setError("");
    try {
      const rev = await apiRequest(`/api/billing/invoices/${reverseTarget.id}/reverse`, {
        method: "POST",
        body: { reason },
      });
      setReverseTarget(null);
      setSuccessMsg(`Reversed invoice ${rev.invoice_number}.`);
      await Promise.all([loadInvoices(), loadCustomers()]);
    } catch (err) {
      setError(err.message || "Unable to reverse invoice.");
      setReverseTarget(null);
    } finally {
      setReversing(false);
    }
  }

  async function handlePostDraftReturn(ret) {
    setError("");
    setSuccessMsg("");
    try {
      const idemKey =
        typeof crypto !== "undefined" && crypto.randomUUID
          ? `srp-${crypto.randomUUID()}`
          : `srp-${Date.now()}`;
      const posted = await apiRequest(`/api/billing/returns/${ret.id}/post`, {
        method: "POST",
        headers: { "Idempotency-Key": idemKey },
        body: { idempotency_key: idemKey },
      });
      setSuccessMsg(
        `Posted sales return ${posted.return_number} (${posted.credit_note_number}).`
      );
      await Promise.all([loadSalesReturns(), loadInvoices(), loadCustomers(), loadMasterContext()]);
    } catch (err) {
      setError(err.message || "Unable to post sales return.");
    }
  }

  async function handleReverseSalesReturn(reasonText) {
    if (!reverseReturnTarget) return;
    setReversingReturn(true);
    setError("");
    try {
      const rev = await apiRequest(`/api/billing/returns/${reverseReturnTarget.id}/reverse`, {
        method: "POST",
        body: { reason: reasonText },
      });
      setReverseReturnTarget(null);
      setSuccessMsg(`Reversed sales return ${rev.return_number}.`);
      await Promise.all([loadSalesReturns(), loadInvoices(), loadCustomers(), loadMasterContext()]);
    } catch (err) {
      setError(err.message || "Unable to reverse sales return.");
      setReverseReturnTarget(null);
    } finally {
      setReversingReturn(false);
    }
  }

  return (
    <>
      <div className="page-header-row">
        <div>
          <h1 className="page-title">Billing / Invoice Generation</h1>
          <div className="page-breadcrumb">Adinath Agro Service / Billing</div>
          <p className="page-subtitle">
            Create customer invoices, record progressive deliveries, manage receipts and print A4 GST bills
          </p>
        </div>

        <div className="header-actions">
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => {
              setEditingCustomer(null);
              setCustomerModalOpen(true);
            }}
          >
            <UserPlus size={15} /> New Customer
          </button>
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => {
              resetInvoiceBuilder();
              setTab("new_invoice");
            }}
          >
            <Plus size={15} /> New Invoice
          </button>
        </div>
      </div>

      <div className="tab-strip">
        <button
          type="button"
          className={`tab-btn${tab === "new_invoice" ? " active" : ""}`}
          onClick={() => setTab("new_invoice")}
        >
          {editingDraftId ? "Edit Draft Invoice" : "New Invoice"}
        </button>
        <button
          type="button"
          className={`tab-btn${tab === "register" ? " active" : ""}`}
          onClick={() => setTab("register")}
        >
          Invoice Register ({invTotal})
        </button>
        <button
          type="button"
          className={`tab-btn${tab === "returns" ? " active" : ""}`}
          onClick={() => setTab("returns")}
        >
          Sales Returns ({retTotal})
        </button>
        <button
          type="button"
          className={`tab-btn${tab === "customers" ? " active" : ""}`}
          onClick={() => setTab("customers")}
        >
          Customers ({custTotal})
        </button>
        <button
          type="button"
          className={`tab-btn${tab === "receipts" ? " active" : ""}`}
          onClick={() => setTab("receipts")}
        >
          Receipts &amp; Advances ({recTotal})
        </button>
        <button
          type="button"
          className={`tab-btn${tab === "customer_ledger" ? " active" : ""}`}
          onClick={() => setTab("customer_ledger")}
        >
          Customer Ledger
        </button>
      </div>

      {error && (
        <div className="alert alert-error">
          <AlertCircle size={16} />
          <span>{error}</span>
        </div>
      )}
      {successMsg && (
        <div className="alert alert-success">
          <CheckCircle2 size={16} />
          <span>{successMsg}</span>
        </div>
      )}

      {tab === "new_invoice" && (
        <div className="billing-split-layout">
          <div style={{ display: "grid", gap: 16 }}>
            <div className="card">
              <div className="card-header">
                <h2 className="card-title">Customer Details</h2>
                {selectedCustomer && (
                  <div className="header-actions">
                    <span className="badge badge-info">{selectedCustomer.customer_category}</span>
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      onClick={() => setHistoryCustomerId(selectedCustomer.id)}
                    >
                      <History size={13} /> History
                    </button>
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      onClick={() => navigate(`/reports/customer-ledger/${c.id}`)}
                      title="Open Customer Account Statement"
                    >
                      <FileText size={13} /> Statement
                    </button>
                  </div>
                )}
              </div>
              <div className="modal-body">
                <div className="form-grid-3">
                  <div className="field">
                    <label>Customer *</label>
                    <select
                      className="select"
                      value={selectedCustomerId}
                      onChange={(e) => setSelectedCustomerId(e.target.value)}
                    >
                      <option value="">Select customer...</option>
                      {allCustomers.map((c) => (
                        <option key={c.id} value={c.id}>
                          {c.name}
                          {c.phone ? ` (${c.phone})` : ""} — {c.customer_code}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div className="field">
                    <label>Invoice Date *</label>
                    <input
                      type="date"
                      className="input"
                      value={invoiceDate}
                      onChange={(e) => setInvoiceDate(e.target.value)}
                    />
                  </div>
                  <div className="field">
                    <label>Due Date</label>
                    <input
                      type="date"
                      className="input"
                      value={dueDate}
                      onChange={(e) => setDueDate(e.target.value)}
                    />
                  </div>
                </div>

                {selectedCustomer && (
                  <div
                    style={{
                      display: "flex",
                      flexWrap: "wrap",
                      gap: 14,
                      fontSize: "0.8rem",
                      color: "var(--text-muted)",
                    }}
                  >
                    <span>
                      GSTIN: <strong>{selectedCustomer.gstin || "Unregistered"}</strong>
                    </span>
                    <span>
                      State: <strong>{selectedCustomer.state_code || "Local"}</strong>
                    </span>
                    <span>
                      Credit Limit: <strong>{formatCurrency(selectedCustomer.credit_limit)}</strong>
                    </span>
                    <span>
                      Outstanding: <strong>{formatCurrency(selectedCustomer.outstanding_balance)}</strong>
                    </span>
                    <span>
                      Supply Type:{" "}
                      <strong>
                        {supplyType === "INTER_STATE"
                          ? "Inter-State (IGST)"
                          : "Intra-State (CGST + SGST)"}
                      </strong>
                    </span>
                  </div>
                )}

                {creditExceeded && (
                  <div
                    className="alert"
                    style={{
                      background: "#fef3c7",
                      color: "#92400e",
                      border: "1px solid #f59e0b",
                      justifyContent: "space-between",
                    }}
                  >
                    <span>
                      Customer credit limit ({formatCurrency(selectedCustomer.credit_limit)}) exceeded!
                    </span>
                    {canOverrideCredit && (
                      <label className="checkbox-label">
                        <input
                          type="checkbox"
                          checked={overrideCredit}
                          onChange={(e) => setOverrideCredit(e.target.checked)}
                        />
                        <span>Override Credit Limit</span>
                      </label>
                    )}
                  </div>
                )}
              </div>
            </div>

            <div className="card">
              <div className="card-header">
                <h2 className="card-title">Invoice Items</h2>
                <div className="toolbar-group" style={{ width: 280 }}>
                  <div className="input-icon-wrap" style={{ flex: 1 }}>
                    <Search size={14} className="input-icon-left" />
                    <input
                      className="input input-with-icon"
                      placeholder="Search product by name or SKU..."
                      value={productQuery}
                      onChange={(e) => {
                        setProductQuery(e.target.value);
                        loadProductsBySearch(e.target.value);
                      }}
                    />
                  </div>
                </div>
              </div>

              <div className="modal-body" style={{ paddingBottom: 10 }}>
                <div
                  style={{
                    display: "grid",
                    gridTemplateColumns: "2fr 1fr 0.7fr 0.9fr 0.8fr auto",
                    gap: 10,
                    alignItems: "end",
                  }}
                >
                  <div className="field">
                    <label>Product *</label>
                    <select
                      className="select"
                      value={selectedProductId}
                      onChange={(e) => handleSelectProductChange(e.target.value)}
                    >
                      <option value="">Select product...</option>
                      {productCatalog.map((p) => (
                        <option key={p.id} value={p.id}>
                          {p.name} ({p.sku}) — Sellable: {formatQuantity(p.sellable_quantity ?? p.quantity_on_hand)} {p.base_uom}
                          {Number(p.expired_quantity || 0) > 0
                            ? ` (Expired ${formatQuantity(p.expired_quantity)} blocked)`
                            : ""}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div className="field">
                    <label>Unit</label>
                    <select
                      className="select"
                      value={lineUom}
                      onChange={(e) => handleLineUomChange(e.target.value)}
                    >
                      {(selectedProduct?.uom_options || []).map((u) => (
                        <option key={u.uom_name} value={u.uom_name}>
                          {u.uom_name} ({formatQuantity(u.factor_to_base)})
                        </option>
                      ))}
                    </select>
                  </div>
                  <div className="field">
                    <label>Quantity *</label>
                    <input
                      type="number"
                      step="0.001"
                      min="0.001"
                      className="input num"
                      value={lineQty}
                      onChange={(e) => setLineQty(e.target.value)}
                    />
                  </div>
                  <div className="field">
                    <label>Price (₹)</label>
                    <input
                      type="number"
                      step="0.01"
                      min="0"
                      className="input num"
                      value={linePrice}
                      disabled={!canOverridePrice}
                      onChange={(e) => setLinePrice(e.target.value)}
                    />
                  </div>
                  <div className="field">
                    <label>Disc (₹)</label>
                    <input
                      type="number"
                      step="0.01"
                      min="0"
                      className="input num"
                      value={lineDisc}
                      disabled={!canOverrideDiscount}
                      onChange={(e) => setLineDisc(e.target.value)}
                    />
                  </div>
                  <button
                    type="button"
                    className="btn btn-primary"
                    onClick={handleAddLineItem}
                    style={{ height: 36 }}
                  >
                    Add Item
                  </button>
                </div>
              </div>

              <div className="table-wrap">
                <table className="erp-table">
                  <thead>
                    <tr>
                      <th>#</th>
                      <th>Product</th>
                      <th>Unit</th>
                      <th className="text-right">Qty</th>
                      <th className="text-right">Rate (₹)</th>
                      <th className="text-right">Disc (₹)</th>
                      <th className="text-right">GST</th>
                      <th className="text-right">Amount (₹)</th>
                      <th className="text-right">Action</th>
                    </tr>
                  </thead>
                  <tbody>
                    {!preview.lines.length ? (
                      <tr>
                        <td colSpan={9} className="empty-state">
                          No items added yet. Search and add products above.
                        </td>
                      </tr>
                    ) : (
                      preview.lines.map((item, idx) => (
                        <tr key={item.key}>
                          <td className="num">{idx + 1}</td>
                          <td>
                            <div style={{ fontWeight: 500 }}>{item.name}</div>
                            <div style={{ fontSize: "0.73rem", color: "var(--text-muted)" }}>
                              {item.sku}
                            </div>
                          </td>
                          <td>{item.entered_uom}</td>
                          <td className="text-right" style={{ width: 90 }}>
                            <input
                              type="number"
                              step="0.001"
                              min="0.001"
                              className="input num"
                              style={{ padding: "4px 6px", textAlign: "right" }}
                              value={item.quantity}
                              onChange={(e) => {
                                const val = Number(e.target.value || 0);
                                setDraftItems((prev) =>
                                  prev.map((row) =>
                                    row.key === item.key ? { ...row, quantity: val } : row
                                  )
                                );
                              }}
                            />
                          </td>
                          <td className="text-right" style={{ width: 100 }}>
                            <input
                              type="number"
                              step="0.01"
                              min="0"
                              className="input num"
                              style={{ padding: "4px 6px", textAlign: "right" }}
                              disabled={!canOverridePrice}
                              value={item.unit_price}
                              onChange={(e) => {
                                const val = Number(e.target.value || 0);
                                setDraftItems((prev) =>
                                  prev.map((row) =>
                                    row.key === item.key ? { ...row, unit_price: val } : row
                                  )
                                );
                              }}
                            />
                          </td>
                          <td className="text-right num">{formatPrice(item.item_discount)}</td>
                          <td className="text-right num">
                            {item.gst_rate}% ({formatPrice(item.tax_amount)})
                          </td>
                          <td className="text-right num" style={{ fontWeight: 600 }}>
                            {formatPrice(item.line_total)}
                          </td>
                          <td className="text-right">
                            <button
                              type="button"
                              className="btn btn-secondary btn-sm"
                              onClick={() =>
                                setDraftItems((prev) => prev.filter((r) => r.key !== item.key))
                              }
                            >
                              <Trash2 size={13} />
                            </button>
                          </td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>

              <div className="modal-body" style={{ paddingTop: 10 }}>
                <div className="form-grid-2">
                  <div className="field">
                    <label>Place of Supply (2-digit State Code)</label>
                    <input
                      className="input num"
                      maxLength={2}
                      value={posStateCode}
                      onChange={(e) => setPosStateCode(e.target.value)}
                      placeholder={
                        selectedCustomer?.state_code || shopSettings?.state_code || "Auto-detected"
                      }
                    />
                  </div>
                  <div className="field">
                    <label>Invoice Notes</label>
                    <input
                      className="input"
                      value={notes}
                      onChange={(e) => setNotes(e.target.value)}
                      placeholder="Optional delivery instructions or bill notes"
                    />
                  </div>
                </div>
              </div>
            </div>
          </div>

          <div className="card billing-summary-panel">
            <div className="card-header">
              <h2 className="card-title">Billing Summary</h2>
              <span className="num" style={{ fontSize: "0.82rem", color: "var(--text-muted)" }}>
                {preview.lines.length} items · {formatQuantity(preview.totalQuantity)} units
              </span>
            </div>
            <div className="modal-body" style={{ gap: 10 }}>
              <div className="summary-row">
                <span>Subtotal (Taxable)</span>
                <span className="num">{formatCurrency(preview.subtotalTaxable)}</span>
              </div>
              <div className="summary-row">
                <span>Item Discounts</span>
                <span className="num">-{formatCurrency(preview.itemDiscountTotal)}</span>
              </div>
              <div className="summary-row">
                <span>Invoice Discount (₹)</span>
                <input
                  type="number"
                  step="0.01"
                  min="0"
                  className="input num"
                  style={{ width: 110, padding: "4px 8px", textAlign: "right" }}
                  disabled={!canOverrideDiscount}
                  value={invoiceDiscount}
                  onChange={(e) => setInvoiceDiscount(e.target.value)}
                />
              </div>

              {supplyType === "INTRA_STATE" ? (
                <>
                  <div className="summary-row">
                    <span>CGST Total</span>
                    <span className="num">{formatCurrency(preview.cgstTotal)}</span>
                  </div>
                  <div className="summary-row">
                    <span>SGST Total</span>
                    <span className="num">{formatCurrency(preview.sgstTotal)}</span>
                  </div>
                </>
              ) : (
                <div className="summary-row">
                  <span>IGST Total</span>
                  <span className="num">{formatCurrency(preview.igstTotal)}</span>
                </div>
              )}

              <div className="summary-row">
                <label className="checkbox-label">
                  <input
                    type="checkbox"
                    checked={applyRoundOff}
                    onChange={(e) => setApplyRoundOff(e.target.checked)}
                  />
                  <span>Round Off</span>
                </label>
                <span className="num">{formatCurrency(preview.roundOffAmount)}</span>
              </div>

              <div className="summary-row grand">
                <span>Grand Total</span>
                <span className="num">{formatCurrency(preview.grandTotal)}</span>
              </div>

              <div className="amount-words-box">{preview.amountInWords}</div>

              <div
                className="card"
                style={{ padding: 11, background: "var(--bg-subtle)", gap: 8 }}
              >
                <label className="checkbox-label" style={{ fontWeight: 600 }}>
                  <input
                    type="checkbox"
                    checked={collectOnPost}
                    onChange={(e) => {
                      const chk = e.target.checked;
                      setCollectOnPost(chk);
                      if (chk && !payAmount) {
                        setPayAmount(preview.grandTotal.toFixed(2));
                      }
                    }}
                  />
                  <span>Record Initial Payment on Post</span>
                </label>

                {collectOnPost && (
                  <div style={{ display: "grid", gap: 8 }}>
                    <div className="form-grid-2">
                      <div className="field">
                        <label>Mode</label>
                        <select
                          className="select"
                          value={payMode}
                          onChange={(e) => setPayMode(e.target.value)}
                        >
                          <option value="CASH">Cash</option>
                          <option value="UPI">UPI (Offline Verify)</option>
                          <option value="BANK">Bank Transfer</option>
                          <option value="CHEQUE">Cheque</option>
                          <option value="OTHER">Other</option>
                        </select>
                      </div>
                      <div className="field">
                        <label>Amount (₹)</label>
                        <input
                          type="number"
                          step="0.01"
                          min="0"
                          className="input num"
                          value={payAmount}
                          onChange={(e) => setPayAmount(e.target.value)}
                        />
                      </div>
                    </div>
                    <div className="field">
                      <label>Payment Reference No.</label>
                      <input
                        className="input"
                        value={payRef}
                        onChange={(e) => setPayRef(e.target.value)}
                        placeholder="Optional UTR / Cheque / Cash ref"
                      />
                    </div>
                  </div>
                )}
              </div>

              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8, marginTop: 4 }}>
                <button
                  type="button"
                  className="btn btn-secondary"
                  disabled={savingInvoice}
                  onClick={() => saveOrPostInvoice({ postImmediately: false })}
                >
                  Save Draft
                </button>
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={savingInvoice}
                  onClick={() => saveOrPostInvoice({ postImmediately: true })}
                >
                  {savingInvoice ? "Posting..." : "Post Invoice"}
                </button>
              </div>
              <button
                type="button"
                className="btn btn-secondary"
                style={{ width: "100%", justifyContent: "center" }}
                disabled={savingInvoice}
                onClick={() => saveOrPostInvoice({ postImmediately: true, openPrint: true })}
              >
                <Printer size={15} /> Post &amp; Print A4 Invoice
              </button>
            </div>
          </div>
        </div>
      )}

      {tab === "register" && (
        <div className="card">
          <div className="card-header">
            <h2 className="card-title">Invoice Register</h2>
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={() => {
                setInvSearch("");
                setInvCustomerFilter("");
                setInvPayStatus("");
                setInvDelStatus("");
                setInvFinStatus("");
                setInvFromDate("");
                setInvToDate("");
                setInvPage(1);
              }}
            >
              Reset Filters
            </button>
          </div>
          <div className="toolbar" style={{ padding: "12px 18px", borderBottom: "1px solid var(--border-subtle)" }}>
            <div className="toolbar-group" style={{ flexWrap: "wrap", width: "100%" }}>
              <div className="input-icon-wrap" style={{ minWidth: 210, flex: "1 1 210px" }}>
                <Search size={14} className="input-icon-left" />
                <input
                  className="input input-with-icon"
                  placeholder="Invoice No., Customer, GSTIN..."
                  value={invSearch}
                  onChange={(e) => {
                    setInvSearch(e.target.value);
                    setInvPage(1);
                  }}
                />
              </div>
              <select
                className="select"
                style={{ maxWidth: 190 }}
                value={invCustomerFilter}
                onChange={(e) => {
                  setInvCustomerFilter(e.target.value);
                  setInvPage(1);
                }}
              >
                <option value="">All Customers</option>
                {allCustomers.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))}
              </select>
              <select
                className="select"
                style={{ maxWidth: 145 }}
                value={invPayStatus}
                onChange={(e) => {
                  setInvPayStatus(e.target.value);
                  setInvPage(1);
                }}
              >
                <option value="">All Payments</option>
                <option value="UNPAID">Unpaid</option>
                <option value="PARTIAL">Partial</option>
                <option value="PAID">Paid</option>
                <option value="REVERSED">Reversed</option>
              </select>
              <select
                className="select"
                style={{ maxWidth: 165 }}
                value={invDelStatus}
                onChange={(e) => {
                  setInvDelStatus(e.target.value);
                  setInvPage(1);
                }}
              >
                <option value="">All Deliveries</option>
                <option value="NOT_DELIVERED">Not Delivered</option>
                <option value="PARTIALLY_DELIVERED">Partially Delivered</option>
                <option value="DELIVERED">Delivered</option>
              </select>
              <select
                className="select"
                style={{ maxWidth: 135 }}
                value={invFinStatus}
                onChange={(e) => {
                  setInvFinStatus(e.target.value);
                  setInvPage(1);
                }}
              >
                <option value="">All Status</option>
                <option value="POSTED">Posted</option>
                <option value="DRAFT">Draft</option>
                <option value="REVERSED">Reversed</option>
              </select>
              <input
                type="date"
                className="input"
                style={{ maxWidth: 145 }}
                value={invFromDate}
                onChange={(e) => setInvFromDate(e.target.value)}
                title="From Date"
              />
              <input
                type="date"
                className="input"
                style={{ maxWidth: 145 }}
                value={invToDate}
                onChange={(e) => setInvToDate(e.target.value)}
                title="To Date"
              />
            </div>
          </div>

          <DataTable
            columns={[
              {
                key: "inv_no",
                label: "Invoice No.",
                cellClassName: "num",
                render: (inv) => (
                  <div>
                    <strong>{inv.invoice_number}</strong>
                    <div style={{ fontSize: "0.72rem", color: "var(--text-muted)" }}>
                      {inv.financial_status}
                    </div>
                  </div>
                ),
              },
              { key: "date", label: "Date", render: (inv) => inv.invoice_date },
              {
                key: "customer",
                label: "Customer",
                render: (inv) => (
                  <div>
                    <div style={{ fontWeight: 500 }}>{inv.customer_name_snapshot}</div>
                    {inv.customer_gstin_snapshot && (
                      <div style={{ fontSize: "0.72rem", color: "var(--text-muted)" }}>
                        {inv.customer_gstin_snapshot}
                      </div>
                    )}
                  </div>
                ),
              },
              {
                key: "total",
                label: "Total (₹)",
                headerClassName: "text-right",
                cellClassName: "text-right num",
                render: (inv) => <strong>{formatPrice(inv.grand_total)}</strong>,
              },
              {
                key: "rec",
                label: "Received (₹)",
                headerClassName: "text-right",
                cellClassName: "text-right num",
                render: (inv) => formatPrice(inv.amount_received),
              },
              {
                key: "out",
                label: "Outstanding (₹)",
                headerClassName: "text-right",
                cellClassName: "text-right num",
                render: (inv) => formatPrice(inv.outstanding_amount),
              },
              {
                key: "pay_status",
                label: "Payment Status",
                render: (inv) => (
                  <span className={`badge ${PAYMENT_BADGES[inv.payment_status] || "badge-neutral"}`}>
                    {inv.payment_status}
                  </span>
                ),
              },
              {
                key: "del_status",
                label: "Delivery Status",
                render: (inv) => (
                  <span
                    className={`badge ${DELIVERY_BADGES[inv.delivery_status] || "badge-neutral"}`}
                  >
                    {inv.delivery_status}
                  </span>
                ),
              },
              {
                key: "actions",
                label: "Actions",
                headerClassName: "text-right",
                cellClassName: "text-right",
                render: (inv) => (
                  <div className="row-actions">
                    {inv.financial_status === "DRAFT" && (
                      <>
                        <button
                          type="button"
                          className="btn btn-secondary btn-sm"
                          onClick={() => loadDraftIntoBuilder(inv)}
                          title="Edit Draft"
                        >
                          <Edit2 size={13} />
                        </button>
                        <button
                          type="button"
                          className="btn btn-primary btn-sm"
                          onClick={() => handleQuickPostDraft(inv)}
                        >
                          Post
                        </button>
                      </>
                    )}
                    {inv.financial_status === "POSTED" &&
                      inv.delivery_status !== "DELIVERED" && (
                        <button
                          type="button"
                          className="btn btn-secondary btn-sm"
                          onClick={() => setDeliveryInvoice(inv)}
                          title="Record Progressive Stock Delivery"
                        >
                          <PackageCheck size={13} /> Deliver
                        </button>
                      )}
                    {inv.financial_status === "POSTED" &&
                      Number(inv.outstanding_amount) > 0 && (
                        <button
                          type="button"
                          className="btn btn-primary btn-sm"
                          onClick={() => setPaymentInvoice(inv)}
                          title="Record Customer Receipt / Split Payment"
                        >
                          <Banknote size={13} /> Pay
                        </button>
                      )}
                    {inv.financial_status === "POSTED" &&
                      inv.delivery_status !== "NOT_DELIVERED" &&
                      canCreateReturn && (
                        <button
                          type="button"
                          className="btn btn-secondary btn-sm"
                          onClick={() => {
                            setReturnSourceInvoiceId(inv.id);
                            setReturnModalOpen(true);
                          }}
                          title="Create Sales Return"
                        >
                          <Undo2 size={13} /> Return
                        </button>
                      )}
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      onClick={() => setPrintInvoiceId(inv.id)}
                      title="Print A4 Invoice"
                    >
                      <Printer size={13} />
                    </button>
                    {inv.financial_status === "POSTED" &&
                      canReverse &&
                      Number(inv.amount_received) === 0 &&
                      inv.delivery_status === "NOT_DELIVERED" && (
                        <button
                          type="button"
                          className="btn btn-secondary btn-sm"
                          onClick={() => setReverseTarget(inv)}
                          title="Reverse Invoice"
                        >
                          <RotateCcw size={13} />
                        </button>
                      )}
                  </div>
                ),
              },
            ]}
            rows={invoices}
            rowKey={(inv) => inv.id}
            loading={invLoading}
            page={invPage}
            pageSize={15}
            total={invTotal}
            onPageChange={setInvPage}
          />
        </div>
      )}

      {tab === "returns" && (
        <div className="card">
          <div className="card-header">
            <h2 className="card-title">Sales Return &amp; Credit Note Register</h2>
            <div className="header-actions">
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => {
                  setRetSearch("");
                  setRetCustomerFilter("");
                  setRetStatusFilter("");
                  setRetRefundFilter("");
                  setRetFromDate("");
                  setRetToDate("");
                  setRetPage(1);
                }}
              >
                Reset Filters
              </button>
              {canCreateReturn && (
                <button
                  type="button"
                  className="btn btn-primary btn-sm"
                  onClick={() => {
                    setReturnSourceInvoiceId(null);
                    setReturnModalOpen(true);
                  }}
                >
                  <Plus size={14} /> New Sales Return
                </button>
              )}
            </div>
          </div>

          <div
            className="toolbar"
            style={{ padding: "12px 18px", borderBottom: "1px solid var(--border-subtle)" }}
          >
            <div className="toolbar-group" style={{ flexWrap: "wrap", width: "100%" }}>
              <div className="input-icon-wrap" style={{ minWidth: 210, flex: "1 1 210px" }}>
                <Search size={14} className="input-icon-left" />
                <input
                  className="input input-with-icon"
                  placeholder="Return No., Credit Note, Invoice, Customer..."
                  value={retSearch}
                  onChange={(e) => {
                    setRetSearch(e.target.value);
                    setRetPage(1);
                  }}
                />
              </div>
              <select
                className="select"
                style={{ maxWidth: 190 }}
                value={retCustomerFilter}
                onChange={(e) => {
                  setRetCustomerFilter(e.target.value);
                  setRetPage(1);
                }}
              >
                <option value="">All Customers</option>
                {allCustomers.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))}
              </select>
              <select
                className="select"
                style={{ maxWidth: 145 }}
                value={retStatusFilter}
                onChange={(e) => {
                  setRetStatusFilter(e.target.value);
                  setRetPage(1);
                }}
              >
                <option value="">All Status</option>
                <option value="DRAFT">Draft</option>
                <option value="POSTED">Posted</option>
                <option value="REVERSED">Reversed</option>
              </select>
              <select
                className="select"
                style={{ maxWidth: 165 }}
                value={retRefundFilter}
                onChange={(e) => {
                  setRetRefundFilter(e.target.value);
                  setRetPage(1);
                }}
              >
                <option value="">All Refund Status</option>
                <option value="UNSETTLED">Unsettled</option>
                <option value="PARTIAL">Partial</option>
                <option value="SETTLED">Settled</option>
                <option value="REVERSED">Reversed</option>
              </select>
              <input
                type="date"
                className="input"
                style={{ maxWidth: 145 }}
                value={retFromDate}
                onChange={(e) => {
                  setRetFromDate(e.target.value);
                  setRetPage(1);
                }}
                title="From Date"
              />
              <input
                type="date"
                className="input"
                style={{ maxWidth: 145 }}
                value={retToDate}
                onChange={(e) => {
                  setRetToDate(e.target.value);
                  setRetPage(1);
                }}
                title="To Date"
              />
            </div>
          </div>

          <DataTable
            columns={[
              {
                key: "ret_no",
                label: "Return No.",
                cellClassName: "num",
                render: (sr) => (
                  <div>
                    <strong>{sr.return_number}</strong>
                    {sr.credit_note_number && (
                      <div style={{ fontSize: "0.72rem", color: "var(--text-muted)" }}>
                        {sr.credit_note_number}
                      </div>
                    )}
                  </div>
                ),
              },
              {
                key: "orig_inv",
                label: "Original Invoice",
                cellClassName: "num",
                render: (sr) => sr.original_invoice_number,
              },
              { key: "cust", label: "Customer", render: (sr) => sr.customer_name_snapshot },
              { key: "date", label: "Return Date", render: (sr) => sr.return_date },
              {
                key: "qty",
                label: "Returned Qty",
                headerClassName: "text-right",
                cellClassName: "text-right num",
                render: (sr) =>
                  formatQuantity(
                    (sr.items || []).reduce((acc, it) => acc + Number(it.return_qty || 0), 0)
                  ),
              },
              {
                key: "amt",
                label: "Return Amount (₹)",
                headerClassName: "text-right",
                cellClassName: "text-right num",
                render: (sr) => <strong>{formatPrice(sr.total_return_amount)}</strong>,
              },
              {
                key: "ref_status",
                label: "Refund / Credit",
                render: (sr) => (
                  <span
                    className={`badge ${REFUND_STATUS_BADGES[sr.refund_status] || "badge-neutral"}`}
                  >
                    {sr.refund_status}
                  </span>
                ),
              },
              {
                key: "status",
                label: "Status",
                render: (sr) => (
                  <span className={`badge ${RETURN_STATUS_BADGES[sr.status] || "badge-neutral"}`}>
                    {sr.status}
                  </span>
                ),
              },
              {
                key: "actions",
                label: "Actions",
                headerClassName: "text-right",
                cellClassName: "text-right",
                render: (sr) => (
                  <div className="row-actions">
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      onClick={() => setDetailReturn(sr)}
                      title="View Return Details"
                    >
                      <Eye size={13} /> Details
                    </button>
                    {sr.status === "DRAFT" && canPostReturn && (
                      <button
                        type="button"
                        className="btn btn-primary btn-sm"
                        onClick={() => handlePostDraftReturn(sr)}
                      >
                        Post
                      </button>
                    )}
                    {sr.status === "POSTED" && Number(sr.unsettled_amount) > 0 && canRefund && (
                      <button
                        type="button"
                        className="btn btn-primary btn-sm"
                        onClick={() => setRefundReturn(sr)}
                        title="Issue Refund or Customer Credit"
                      >
                        <Banknote size={13} /> Refund / Credit
                      </button>
                    )}
                    {sr.status === "POSTED" &&
                      canReverse &&
                      Number(sr.cash_refunded_amount) === 0 &&
                      Number(sr.credited_amount) === 0 && (
                        <button
                          type="button"
                          className="btn btn-secondary btn-sm"
                          onClick={() => setReverseReturnTarget(sr)}
                          title="Reverse Sales Return"
                        >
                          <RotateCcw size={13} />
                        </button>
                      )}
                  </div>
                ),
              },
            ]}
            rows={salesReturns}
            rowKey={(sr) => sr.id}
            loading={retLoading}
            page={retPage}
            pageSize={15}
            total={retTotal}
            onPageChange={setRetPage}
            emptyMessage="No sales returns recorded yet."
          />
        </div>
      )}

      {tab === "customers" && (
        <div className="card">
          <div className="card-header">
            <h2 className="card-title">Customer Directory &amp; Balances</h2>
            <div className="toolbar-group">
              <div className="input-icon-wrap" style={{ minWidth: 220 }}>
                <Search size={14} className="input-icon-left" />
                <input
                  className="input input-with-icon"
                  placeholder="Search customer, phone, GSTIN..."
                  value={custSearch}
                  onChange={(e) => {
                    setCustSearch(e.target.value);
                    setCustPage(1);
                  }}
                />
              </div>
              <select
                className="select"
                value={custCategory}
                onChange={(e) => {
                  setCustCategory(e.target.value);
                  setCustPage(1);
                }}
              >
                <option value="">All Categories</option>
                <option value="RETAIL">Retail</option>
                <option value="WHOLESALE">Wholesale</option>
                <option value="DEALER">Dealer</option>
                <option value="INSTITUTIONAL">Institutional</option>
              </select>
            </div>
          </div>

          <DataTable
            columns={[
              {
                key: "code",
                label: "Code",
                cellClassName: "num",
                render: (c) => <strong>{c.customer_code}</strong>,
              },
              {
                key: "name",
                label: "Customer",
                render: (c) => (
                  <div>
                    <div style={{ fontWeight: 500 }}>{c.name}</div>
                    {c.business_name && (
                      <div style={{ fontSize: "0.73rem", color: "var(--text-muted)" }}>
                        {c.business_name}
                      </div>
                    )}
                  </div>
                ),
              },
              { key: "phone", label: "Phone", render: (c) => c.phone || "—" },
              { key: "gstin", label: "GSTIN", render: (c) => c.gstin || "Unregistered" },
              { key: "cat", label: "Category", render: (c) => c.customer_category },
              {
                key: "limit",
                label: "Credit Limit (₹)",
                headerClassName: "text-right",
                cellClassName: "text-right num",
                render: (c) => formatPrice(c.credit_limit),
              },
              {
                key: "out",
                label: "Outstanding (₹)",
                headerClassName: "text-right",
                cellClassName: "text-right num",
                render: (c) => <strong>{formatPrice(c.outstanding_balance)}</strong>,
              },
              {
                key: "adv",
                label: "Advance (₹)",
                headerClassName: "text-right",
                cellClassName: "text-right num",
                render: (c) => formatPrice(c.unallocated_advance),
              },
              {
                key: "actions",
                label: "Actions",
                headerClassName: "text-right",
                cellClassName: "text-right",
                render: (c) => (
                  <div className="row-actions">
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      onClick={() => setHistoryCustomerId(c.id)}
                      title="Customer History & Advance Allocation"
                    >
                      <History size={13} /> History
                    </button>
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      onClick={() => navigate(`/reports/customer-ledger/${c.id}`)}
                      title="Open Customer Account Statement"
                    >
                      <FileText size={13} /> Statement
                    </button>
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      onClick={() => {
                        setEditingCustomer(c);
                        setCustomerModalOpen(true);
                      }}
                    >
                      <Edit2 size={13} />
                    </button>
                  </div>
                ),
              },
            ]}
            rows={customers}
            rowKey={(c) => c.id}
            loading={custLoading}
            page={custPage}
            pageSize={15}
            total={custTotal}
            onPageChange={setCustPage}
          />
        </div>
      )}

      {tab === "customer_ledger" && <CustomerLedgerPanel />}

      {tab === "receipts" && (
        <div className="card">
          <div className="card-header">
            <h2 className="card-title">Customer Receipts &amp; Offline Settlement Verification</h2>
            <div className="toolbar-group">
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => navigate("/reports?tab=cash_bank&view=upi")}
              >
                Open UPI &amp; Settlement Register
              </button>
              <select
                className="select"
                value={recModeFilter}
                onChange={(e) => {
                  setRecModeFilter(e.target.value);
                  setRecPage(1);
                }}
              >
                <option value="">All Payment Modes</option>
                <option value="CASH">Cash</option>
                <option value="UPI">UPI</option>
                <option value="BANK">Bank</option>
                <option value="CHEQUE">Cheque</option>
                <option value="OTHER">Other</option>
              </select>
              <select
                className="select"
                value={recStatusFilter}
                onChange={(e) => {
                  setRecStatusFilter(e.target.value);
                  setRecPage(1);
                }}
              >
                <option value="">All Settlement Status</option>
                <option value="CONFIRMED">Confirmed</option>
                <option value="PENDING_VERIFICATION">Pending Verification</option>
              </select>
            </div>
          </div>

          <DataTable
            columns={[
              {
                key: "num",
                label: "Receipt No.",
                cellClassName: "num",
                render: (r) => <strong>{r.receipt_number}</strong>,
              },
              { key: "date", label: "Date", render: (r) => r.receipt_date },
              { key: "cust", label: "Customer", render: (r) => r.customer_name },
              { key: "mode", label: "Mode", render: (r) => r.payment_mode },
              { key: "ref", label: "Reference", render: (r) => r.reference_number || "—" },
              {
                key: "status",
                label: "Settlement",
                render: (r) => (
                  <span
                    className={`badge ${r.settlement_status === "CONFIRMED" ? "badge-success" : "badge-warn"
                      }`}
                  >
                    {r.settlement_status}
                  </span>
                ),
              },
              {
                key: "tot",
                label: "Total (₹)",
                headerClassName: "text-right",
                cellClassName: "text-right num",
                render: (r) => formatPrice(r.total_amount),
              },
              {
                key: "unalloc",
                label: "Unallocated (₹)",
                headerClassName: "text-right",
                cellClassName: "text-right num",
                render: (r) => formatPrice(r.unallocated_amount),
              },
              {
                key: "actions",
                label: "Action",
                headerClassName: "text-right",
                cellClassName: "text-right",
                render: (r) => (
                  <div className="row-actions">
                    {r.settlement_status === "PENDING_VERIFICATION" && canConfirmSettlement && (
                      <button
                        type="button"
                        className="btn btn-primary btn-sm"
                        onClick={() => handleConfirmSettlement(r)}
                      >
                        Confirm Settlement
                      </button>
                    )}
                    {r.settlement_status === "CONFIRMED" &&
                      Number(r.unallocated_amount) > 0 && (
                        <button
                          type="button"
                          className="btn btn-secondary btn-sm"
                          onClick={() => setHistoryCustomerId(r.customer_id)}
                        >
                          Allocate Advance
                        </button>
                      )}
                  </div>
                ),
              },
            ]}
            rows={receipts}
            rowKey={(r) => r.id}
            loading={recLoading}
            page={recPage}
            pageSize={15}
            total={recTotal}
            onPageChange={setRecPage}
          />
        </div>
      )}

      {customerModalOpen && (
        <CustomerModal
          customer={editingCustomer}
          onClose={() => {
            setCustomerModalOpen(false);
            setEditingCustomer(null);
          }}
          onSaved={async (saved) => {
            setCustomerModalOpen(false);
            setEditingCustomer(null);
            setSuccessMsg(`Saved customer ${saved.name} (${saved.customer_code}).`);
            await Promise.all([loadCustomers(), loadMasterContext()]);
            setSelectedCustomerId(saved.id);
          }}
        />
      )}

      {historyCustomerId && (
        <CustomerHistoryModal
          customerId={historyCustomerId}
          onClose={() => setHistoryCustomerId(null)}
          onChanged={async () => {
            await Promise.all([loadCustomers(), loadInvoices(), loadReceipts()]);
          }}
        />
      )}

      {deliveryInvoice && (
        <DeliveryModal
          invoice={deliveryInvoice}
          onClose={() => setDeliveryInvoice(null)}
          onSaved={async (del) => {
            setDeliveryInvoice(null);
            setSuccessMsg(
              `Posted delivery ${del.delivery_number} (COGS: ${formatCurrency(del.total_cogs_value)}).`
            );
            await Promise.all([loadInvoices(), loadMasterContext()]);
          }}
        />
      )}

      {paymentInvoice && (
        <ReceiptPaymentModal
          invoice={paymentInvoice}
          onClose={() => setPaymentInvoice(null)}
          onSaved={async () => {
            setPaymentInvoice(null);
            setSuccessMsg("Payment receipt recorded.");
            await Promise.all([loadInvoices(), loadReceipts(), loadCustomers()]);
          }}
        />
      )}

      {printInvoiceId && (
        <InvoicePrintModal
          invoiceId={printInvoiceId}
          onClose={() => setPrintInvoiceId(null)}
        />
      )}

      {reverseTarget && (
        <ConfirmDialog
          isOpen
          title={`Reverse Invoice ${reverseTarget.invoice_number}`}
          message="Reversing a posted invoice creates an immutable reversal audit record. Enter reversal reason:"
          confirmLabel="Reverse Invoice"
          requireReason
          busy={reversing}
          onCancel={() => setReverseTarget(null)}
          onConfirm={(reason) => handleReverseInvoice(reason)}
        />
      )}

      {returnModalOpen && (
        <SalesReturnModal
          initialInvoiceId={returnSourceInvoiceId}
          canPostReturn={canPostReturn}
          onClose={() => {
            setReturnModalOpen(false);
            setReturnSourceInvoiceId(null);
          }}
          onSaved={async (saved) => {
            setReturnModalOpen(false);
            setReturnSourceInvoiceId(null);
            setSuccessMsg(
              saved.status === "POSTED"
                ? `Posted sales return ${saved.return_number} (${saved.credit_note_number}).`
                : `Saved draft sales return ${saved.return_number}.`
            );
            setTab("returns");
            await Promise.all([
              loadSalesReturns(),
              loadInvoices(),
              loadCustomers(),
              loadMasterContext(),
            ]);
          }}
        />
      )}

      {detailReturn && (
        <SalesReturnDetailModal
          salesReturn={detailReturn}
          onClose={() => setDetailReturn(null)}
          onIssueRefund={
            canRefund && detailReturn.status === "POSTED" && Number(detailReturn.unsettled_amount) > 0
              ? () => {
                const target = detailReturn;
                setDetailReturn(null);
                setRefundReturn(target);
              }
              : null
          }
        />
      )}

      {refundReturn && (
        <RefundSettlementModal
          salesReturn={refundReturn}
          onClose={() => setRefundReturn(null)}
          onSaved={async (rf) => {
            setRefundReturn(null);
            setSuccessMsg(
              `Recorded ${rf.refund_number} (${formatCurrency(rf.amount)} via ${rf.settlement_type}).`
            );
            await Promise.all([
              loadSalesReturns(),
              loadInvoices(),
              loadCustomers(),
              loadReceipts(),
            ]);
          }}
        />
      )}

      {reverseReturnTarget && (
        <ConfirmDialog
          isOpen
          title={`Reverse Sales Return ${reverseReturnTarget.return_number}`}
          message="Reversing a posted sales return reverses stock movements and GL journal entries. Enter reason:"
          confirmLabel="Reverse Return"
          requireReason
          busy={reversingReturn}
          onCancel={() => setReverseReturnTarget(null)}
          onConfirm={(r) => handleReverseSalesReturn(r)}
        />
      )}
    </>
  );
}

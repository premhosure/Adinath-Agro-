import { useEffect, useState } from "react";
import { AlertCircle, Loader2, Printer, X } from "lucide-react";
import { apiRequest } from "../../api/client";
import { formatCurrency, formatPrice, formatQuantity } from "../../utils/formatters";

export default function InvoicePrintModal({ invoiceId, onClose }) {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!invoiceId) return;
    let active = true;
    setLoading(true);
    setError("");
    apiRequest(`/api/billing/invoices/${invoiceId}/print`)
      .then((res) => {
        if (active) setData(res);
      })
      .catch((err) => {
        if (active) setError(err.message || "Unable to load printable invoice.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [invoiceId]);

  const shop = data?.shop;
  const inv = data?.invoice;

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true">
      <div className="modal-panel" style={{ maxWidth: 920 }}>
        <div className="modal-header no-print">
          <h3>A4 Invoice Print View {inv ? `— ${inv.invoice_number}` : ""}</h3>
          <div className="header-actions">
            {inv && (
              <button
                type="button"
                className="btn btn-primary btn-sm"
                onClick={() => window.print()}
              >
                <Printer size={15} /> Print Invoice
              </button>
            )}
            <button type="button" className="btn btn-secondary btn-sm" onClick={onClose}>
              <X size={16} />
            </button>
          </div>
        </div>

        <div className="modal-body" style={{ background: "#edf2f7" }}>
          {error && (
            <div className="alert alert-error">
              <AlertCircle size={16} />
              <span>{error}</span>
            </div>
          )}

          {loading ? (
            <div className="empty-state">
              <span className="loading-inline">
                <Loader2 size={16} className="spin" /> Loading A4 invoice view...
              </span>
            </div>
          ) : (
            shop &&
            inv && (
              <div className="invoice-a4-sheet printable-invoice-area">
                <div className="invoice-a4-header">
                  <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                    <img
                      src="/adinath-logo.webp"
                      alt="Adinath Agro Service"
                      style={{ height: 64, width: "auto", objectFit: "contain" }}
                    />
                  </div>
                  <div>
                    <div
                      style={{
                        fontSize: "1.25rem",
                        fontWeight: 700,
                        color: "var(--navy)",
                        letterSpacing: "0.02em",
                      }}
                    >
                      {shop.shop_name}
                    </div>
                    {shop.business_type && (
                      <div style={{ fontSize: "0.85rem", color: "var(--text-muted)" }}>
                        {shop.business_type}
                      </div>
                    )}
                    {shop.address && (
                      <div style={{ fontSize: "0.82rem", marginTop: 3 }}>{shop.address}</div>
                    )}
                    {(shop.phone || shop.email || shop.gstin) && (
                      <div style={{ fontSize: "0.8rem", marginTop: 3, color: "#334155" }}>
                        {shop.phone && <span>Phone: {shop.phone}</span>}
                        {shop.phone && shop.email && <span> &nbsp;|&nbsp; </span>}
                        {shop.email && <span>Email: {shop.email}</span>}
                        {shop.gstin && (
                          <div>
                            <strong>GSTIN:</strong> {shop.gstin}
                            {shop.state_code ? ` (State Code: ${shop.state_code})` : ""}
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                </div>

                <div className="invoice-a4-badge-row">
                  <div className="invoice-a4-badge">
                    {inv.financial_status === "DRAFT"
                      ? "PROFORMA / DRAFT INVOICE"
                      : inv.financial_status === "REVERSED"
                        ? "REVERSED INVOICE"
                        : "INVOICE"}
                  </div>
                </div>

                <div className="invoice-a4-meta">
                  <div>
                    <div style={{ fontWeight: 700, marginBottom: 4 }}>Bill To:</div>
                    <div style={{ fontWeight: 600 }}>{inv.customer_name_snapshot}</div>
                    {inv.customer_address_snapshot && <div>{inv.customer_address_snapshot}</div>}
                    {inv.customer_phone_snapshot && (
                      <div>Phone: {inv.customer_phone_snapshot}</div>
                    )}
                    {inv.customer_gstin_snapshot && (
                      <div>
                        GSTIN: {inv.customer_gstin_snapshot}
                        {inv.customer_state_code_snapshot
                          ? ` (State ${inv.customer_state_code_snapshot})`
                          : ""}
                      </div>
                    )}
                  </div>
                  <div style={{ display: "grid", gap: 3 }}>
                    <div className="summary-row" style={{ padding: "2px 0", border: "none" }}>
                      <strong>Invoice No.</strong>
                      <span className="num">{inv.invoice_number}</span>
                    </div>
                    <div className="summary-row" style={{ padding: "2px 0", border: "none" }}>
                      <strong>Invoice Date</strong>
                      <span className="num">{inv.invoice_date}</span>
                    </div>
                    {inv.due_date && (
                      <div className="summary-row" style={{ padding: "2px 0", border: "none" }}>
                        <strong>Due Date</strong>
                        <span className="num">{inv.due_date}</span>
                      </div>
                    )}
                    <div className="summary-row" style={{ padding: "2px 0", border: "none" }}>
                      <strong>Supply Type</strong>
                      <span>{inv.supply_type === "INTER_STATE" ? "Inter-State (IGST)" : "Intra-State (CGST+SGST)"}</span>
                    </div>
                    <div className="summary-row" style={{ padding: "2px 0", border: "none" }}>
                      <strong>Delivery / Payment</strong>
                      <span>
                        {inv.delivery_status} · {inv.payment_status}
                      </span>
                    </div>
                  </div>
                </div>

                <div className="table-wrap" style={{ marginTop: 14 }}>
                  <table className="erp-table">
                    <thead>
                      <tr>
                        <th>#</th>
                        <th>Product</th>
                        <th>HSN</th>
                        <th>Unit</th>
                        <th className="text-right">Qty</th>
                        <th className="text-right">Rate (₹)</th>
                        <th className="text-right">Disc (₹)</th>
                        <th className="text-right">GST</th>
                        <th className="text-right">Amount (₹)</th>
                      </tr>
                    </thead>
                    <tbody>
                      {inv.items.map((item) => (
                        <tr key={item.id}>
                          <td className="num">{item.line_number}</td>
                          <td>
                            <div style={{ fontWeight: 500 }}>{item.product_name_snapshot}</div>
                            <div style={{ fontSize: "0.72rem", color: "var(--text-muted)" }}>
                              SKU: {item.product_sku_snapshot}
                            </div>
                          </td>
                          <td className="num">{item.hsn_sac_code_snapshot || "—"}</td>
                          <td>{item.entered_uom}</td>
                          <td className="text-right num">{formatQuantity(item.quantity)}</td>
                          <td className="text-right num">{formatPrice(item.unit_price)}</td>
                          <td className="text-right num">{formatPrice(item.discount_amount)}</td>
                          <td className="text-right num">
                            {Number(item.gst_rate)}% ({formatPrice(item.tax_amount)})
                          </td>
                          <td className="text-right num" style={{ fontWeight: 600 }}>
                            {formatPrice(item.line_total)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                <div
                  style={{
                    display: "grid",
                    gridTemplateColumns: "1.3fr 1fr",
                    gap: 20,
                    marginTop: 16,
                    alignItems: "start",
                  }}
                >
                  <div style={{ display: "grid", gap: 10 }}>
                    <div>
                      <div style={{ fontWeight: 700, marginBottom: 4 }}>Amount in Words:</div>
                      <div className="amount-words-box">{inv.amount_in_words}</div>
                    </div>
                    {data.allocations?.length > 0 && (
                      <div style={{ fontSize: "0.78rem", color: "#334155" }}>
                        <strong>Recorded Receipts:</strong>
                        {data.allocations.map((a, i) => (
                          <div key={i}>
                            {a.receipt_number} ({a.payment_mode}
                            {a.reference_number ? ` · ${a.reference_number}` : ""}): ₹
                            {formatPrice(a.allocated_amount)} [{a.settlement_status}]
                          </div>
                        ))}
                      </div>
                    )}
                    {inv.notes && (
                      <div style={{ fontSize: "0.78rem", color: "var(--text-muted)" }}>
                        <strong>Notes:</strong> {inv.notes}
                      </div>
                    )}
                  </div>

                  <div className="card" style={{ padding: 12 }}>
                    <div className="summary-row">
                      <span>Subtotal Taxable</span>
                      <span className="num">{formatCurrency(inv.subtotal_taxable)}</span>
                    </div>
                    {(Number(inv.item_discount_total) > 0 ||
                      Number(inv.invoice_discount_amount) > 0) && (
                      <div className="summary-row">
                        <span>Discounts</span>
                        <span className="num">
                          -
                          {formatCurrency(
                            Number(inv.item_discount_total) + Number(inv.invoice_discount_amount)
                          )}
                        </span>
                      </div>
                    )}
                    {inv.supply_type === "INTRA_STATE" ? (
                      <>
                        <div className="summary-row">
                          <span>CGST</span>
                          <span className="num">{formatCurrency(inv.cgst_total)}</span>
                        </div>
                        <div className="summary-row">
                          <span>SGST</span>
                          <span className="num">{formatCurrency(inv.sgst_total)}</span>
                        </div>
                      </>
                    ) : (
                      <div className="summary-row">
                        <span>IGST</span>
                        <span className="num">{formatCurrency(inv.igst_total)}</span>
                      </div>
                    )}
                    {Number(inv.round_off_amount) !== 0 && (
                      <div className="summary-row">
                        <span>Round Off</span>
                        <span className="num">{formatCurrency(inv.round_off_amount)}</span>
                      </div>
                    )}
                    <div className="summary-row grand">
                      <span>Grand Total</span>
                      <span className="num">{formatCurrency(inv.grand_total)}</span>
                    </div>
                    <div className="summary-row">
                      <span>Amount Received</span>
                      <span className="num">{formatCurrency(inv.amount_received)}</span>
                    </div>
                    <div className="summary-row" style={{ borderBottom: "none", fontWeight: 600 }}>
                      <span>Outstanding Balance</span>
                      <span className="num">{formatCurrency(inv.outstanding_amount)}</span>
                    </div>
                  </div>
                </div>

                <div className="invoice-a4-footer">
                  <div style={{ fontStyle: "italic", color: "#334155" }}>
                    {shop.invoice_footer_note || "Thank you for your business!"}
                  </div>
                  <div style={{ textAlign: "center", minWidth: 190 }}>
                    <div style={{ borderTop: "1px solid #64748b", paddingTop: 5, fontSize: "0.8rem" }}>
                      {shop.authorized_signatory_name || "Authorized Signature"}
                    </div>
                  </div>
                </div>
              </div>
            )
          )}
        </div>
      </div>
    </div>
  );
}

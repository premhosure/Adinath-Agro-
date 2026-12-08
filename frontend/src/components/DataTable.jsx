import { Loader2 } from "lucide-react";
import { buildVisiblePages } from "../utils/pagination";

export default function DataTable({
  columns,
  rows,
  rowKey,
  loading = false,
  loadingMessage = "Loading records...",
  emptyMessage = "No records found.",
  emptyAction = null,
  pagination = null,
}) {
  const startIdx =
    pagination && pagination.total > 0
      ? (pagination.page - 1) * pagination.pageSize + 1
      : 0;
  const endIdx = pagination
    ? Math.min(pagination.page * pagination.pageSize, pagination.total)
    : 0;
  const totalPages = pagination
    ? Math.max(1, Math.ceil(pagination.total / pagination.pageSize))
    : 1;
  const visiblePages = pagination ? buildVisiblePages(pagination.page, totalPages) : [];

  return (
    <>
      <div className="table-wrap">
        {loading ? (
          <div className="empty-state">
            <span className="loading-inline">
              <Loader2 size={16} className="spin" />
              {loadingMessage}
            </span>
          </div>
        ) : rows.length === 0 ? (
          <div className="empty-state">
            <p style={{ margin: emptyAction ? "0 0 12px" : 0 }}>{emptyMessage}</p>
            {emptyAction}
          </div>
        ) : (
          <table className="erp-table">
            <thead>
              <tr>
                {columns.map((col) => (
                  <th key={col.key} className={col.headerClassName || ""}>
                    {col.label}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((row, idx) => (
                <tr key={rowKey(row, idx)}>
                  {columns.map((col) => (
                    <td key={col.key} className={col.cellClassName || ""}>
                      {col.render(row, idx)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      {pagination && (
        <div className="table-footer">
          <div>
            Showing {startIdx} – {endIdx} of {pagination.total} records
          </div>

          <div className="pagination-group">
            {pagination.onPageSizeChange && (
              <select
                className="select"
                style={{ width: 120, padding: "5px 8px", fontSize: "0.8rem" }}
                value={pagination.pageSize}
                onChange={(e) => pagination.onPageSizeChange(Number(e.target.value))}
              >
                <option value={10}>10 per page</option>
                <option value={20}>20 per page</option>
                <option value={50}>50 per page</option>
              </select>
            )}

            <button
              type="button"
              className="page-btn"
              disabled={pagination.page <= 1}
              onClick={() => pagination.onPageChange(Math.max(1, pagination.page - 1))}
            >
              &lt;
            </button>

            {visiblePages.map((num) => (
              <button
                key={num}
                type="button"
                className={`page-btn${pagination.page === num ? " active" : ""}`}
                onClick={() => pagination.onPageChange(num)}
              >
                {num}
              </button>
            ))}

            <button
              type="button"
              className="page-btn"
              disabled={pagination.page >= totalPages}
              onClick={() =>
                pagination.onPageChange(Math.min(totalPages, pagination.page + 1))
              }
            >
              &gt;
            </button>
          </div>
        </div>
      )}
    </>
  );
}

export function buildVisiblePages(currentPage, totalPages) {
  const maxButtons = 5;
  const start = Math.max(
    1,
    Math.min(currentPage - 2, Math.max(1, totalPages - maxButtons + 1))
  );
  const end = Math.min(totalPages, start + maxButtons - 1);
  const pages = [];
  for (let p = start; p <= end; p += 1) {
    pages.push(p);
  }
  return pages;
}

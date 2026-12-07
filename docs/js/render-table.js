// Table helpers shared by every page (jQuery DataTables).
//
// initDataTable: turns the existing <table id="DataTable"> into a DataTable
// with a "Download Excel" button.
//   order     initial sort; pass [] to keep the order the rows were built in
//   ordering  false disables header-click sorting (clubStatistics: rank order only)
//   autoWidth false keeps the column widths the page set (fixed layout)
function initDataTable(order = [[0, 'asc']], { ordering = true, filename, autoWidth = true } = {}) {
  const table = $("#DataTable").DataTable({
    paging: false,
    ordering,
    autoWidth,
    info: false,
    searching: false,
    order,
  });
  new $.fn.DataTable.Buttons(table, {
    buttons: [{
      extend: "excelHtml5",
      text: "Download Excel",
      className: "btn btn-outline-primary btn-light",
      filename: filename || document.title.split(" — ")[0],
      title: "",
      exportOptions: { format: { body: excelCell } },
    }],
  }).container().appendTo($("#buttons"));
  $(".buttons-excel").removeClass("btn-secondary");
}

// The Excel exporter's number detection reads a comma as a thousands
// separator, so a mark like "11,42" would land in the sheet as 1142.
// Two-decimal marks become real numbers instead (Excel then shows them in
// the reader's locale, e.g. 11,42 in Croatian); any other comma-number is
// kept as text via an invisible zero-width prefix.
function excelCell(data) {
  if (typeof data !== "string") return data;
  const text = data.trim();
  if (/^-?\d+,\d{2}$/.test(text)) return text.replace(",", ".");
  if (/^-?[\d,]+$/.test(text) && text.includes(",")) return "‌" + text;
  return data;
}

// renderDataTable: builds a table from row objects and a column spec
// ({label, field} or {label, format(row)}, plus an optional className for
// that column's cells, default "text-center"), then calls initDataTable.
// fixed: true gives every column the same width on every render (each
// column needs a width, e.g. "12%"), so switching tabs doesn't shift the
// header; see .table-fixed in theme.css.
function renderDataTable(rows, columns, { ordering = true, filename, fixed = false } = {}) {
  $("#DataTableDiv").empty();
  $(".buttons-excel").remove();

  const colgroup = fixed ? `<colgroup>${columns.map(c => `<col style="width:${c.width}">`).join("")}</colgroup>` : "";
  const thead = columns.map(c => `<th class="text-center">${c.label}</th>`).join("");
  const tbody = rows.map(row => {
    const cells = columns.map(c => {
      const value = c.format ? c.format(row) : (row[c.field] ?? "");
      return `<td class="${c.className || "text-center"}">${value}</td>`;
    }).join("");
    return `<tr>${cells}</tr>`;
  }).join("");

  $("#DataTableDiv").append(
    `<table id="DataTable" class="table app-table table-hover align-middle${fixed ? " table-fixed" : ""}">
       ${colgroup}<thead><tr>${thead}</tr></thead><tbody>${tbody}</tbody>
     </table>`
  );

  initDataTable(undefined, { ordering, filename, autoWidth: !fixed });
}

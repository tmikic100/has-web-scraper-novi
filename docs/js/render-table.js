// Table helpers shared by every page (jQuery DataTables).
//
// initDataTable: turns the existing <table id="DataTable"> into a DataTable
// with a "Download Excel" button.
//   order     initial sort; pass [] to keep the order the rows were built in
//   ordering  false disables header-click sorting (clubStatistics: rank order only)
function initDataTable(order = [[0, 'asc']], { ordering = true, filename } = {}) {
  const table = $("#DataTable").DataTable({
    paging: false,
    ordering,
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
// ({label, field} or {label, format(row)}), then calls initDataTable.
function renderDataTable(rows, columns, { ordering = true, filename } = {}) {
  $("#DataTableDiv").empty();
  $(".buttons-excel").remove();

  const thead = columns.map(c => `<th class="text-center">${c.label}</th>`).join("");
  const tbody = rows.map(row => {
    const cells = columns.map(c => {
      const value = c.format ? c.format(row) : (row[c.field] ?? "");
      return `<td class="text-center">${value}</td>`;
    }).join("");
    return `<tr>${cells}</tr>`;
  }).join("");

  $("#DataTableDiv").append(
    `<table id="DataTable" class="table app-table table-hover align-middle">
       <thead><tr>${thead}</tr></thead><tbody>${tbody}</tbody>
     </table>`
  );

  initDataTable(undefined, { ordering, filename });
}

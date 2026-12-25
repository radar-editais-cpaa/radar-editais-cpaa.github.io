/**
 * Captação de Editais — Embrapa Amazônia Ocidental (Manaus/AM)
 * Cole este código em: Planilha Google → Extensões → Apps Script.
 *
 * Recursos:
 *  - doPost(e): recebe o JSON gerado localmente pelo sistema Python e atualiza
 *    automaticamente as 6 abas (sem duplicidade, com cores e links clicáveis).
 *  - Menu "🌿 Embrapa Editais": cria um RASCUNHO no Gmail (nunca envia sozinho)
 *    com destaque prioritário para editais >= R$ 1 milhão.
 */

const SHEET_TOKEN_PROPERTY = 'CPAA_WEBHOOK_TOKEN';

function onOpen() {
  SpreadsheetApp.getUi()
    .createMenu('🌿 Embrapa Editais')
    .addItem('Criar Rascunho do Boletim no Gmail', 'criarRascunhoBoletimGmail')
    .addItem('Atualizar Formatação das Abas', 'formatarTodasAsAbas')
    .addToUi();
}

function _jsonResponse(obj) {
  return ContentService
    .createTextOutput(JSON.stringify(obj))
    .setMimeType(ContentService.MimeType.JSON);
}

function _escapeFormulaUrl(url) {
  return String(url || '').replace(/"/g, '""');
}

function _toHyperlinkRows(rows, headers) {
  const linkColIdx = headers.indexOf('Link Oficial');
  return rows.map(row => {
    const copy = row.slice();
    if (linkColIdx >= 0 && copy[linkColIdx] && /^https?:\/\//i.test(String(copy[linkColIdx]))) {
      copy[linkColIdx] = '=HYPERLINK("' + _escapeFormulaUrl(copy[linkColIdx]) + '"; "Abrir Edital")';
    }
    return copy;
  });
}

function _writeEditalTab(ss, tabName, headers, rows, headerBg, headerFg) {
  let sheet = ss.getSheetByName(tabName);
  if (!sheet) {
    sheet = ss.insertSheet(tabName);
  }
  sheet.clear();

  const headerValues = [headers];
  sheet.getRange(1, 1, 1, headers.length)
    .setValues(headerValues)
    .setBackground(headerBg)
    .setFontColor(headerFg)
    .setFontWeight('bold')
    .setWrap(true)
    .setVerticalAlignment('middle');

  sheet.setFrozenRows(1);

  if (rows && rows.length > 0) {
    const prepared = _toHyperlinkRows(rows, headers);
    sheet.getRange(2, 1, prepared.length, headers.length)
      .setValues(prepared)
      .setWrap(true)
      .setVerticalAlignment('top');

    // Destaca linhas >= R$ 1M e urgentes
    const bgMatrix = rows.map(r => {
      const prio = String(r[0] || '');
      const urg = String(r[2] || '');
      let color = '#FFFFFF';
      if (prio.indexOf('1M') >= 0) color = '#FFF1E6';
      else if (urg.indexOf('URGENTE') >= 0) color = '#FDE8E8';
      else if (urg.indexOf('ATENÇÃO') >= 0) color = '#FEF9C3';
      return new Array(headers.length).fill(color);
    });
    sheet.getRange(2, 1, prepared.length, headers.length).setBackgrounds(bgMatrix);

    // Formato monetário nas colunas de valor BRL
    const gIdx = headers.indexOf('Valor Global Est. (BRL)') + 1;
    const pIdx = headers.indexOf('Valor/Projeto Est. (BRL)') + 1;
    if (gIdx > 0) sheet.getRange(2, gIdx, prepared.length, 1).setNumberFormat('"R$" #,##0.00');
    if (pIdx > 0) sheet.getRange(2, pIdx, prepared.length, 1).setNumberFormat('"R$" #,##0.00');
  }

  // AutoFilter
  if (sheet.getFilter()) sheet.getFilter().remove();
  sheet.getRange(1, 1, Math.max(1, (rows ? rows.length : 0) + 1), headers.length).createFilter();

  // Larguras amigáveis
  const widths = [165, 115, 145, 125, 90, 230, 320, 200, 100, 210, 115, 65, 220, 200, 140, 140, 340, 260, 210, 180, 110, 120];
  widths.forEach((w, idx) => {
    if (idx < headers.length) sheet.setColumnWidth(idx + 1, w);
  });
}

function _writeCategoriaTab(ss, headers, openRows, categories) {
  let sheet = ss.getSheetByName('Por Categoria');
  if (!sheet) sheet = ss.insertSheet('Por Categoria');
  sheet.clear();

  const catIdx = headers.indexOf('Categoria');
  const outRows = [headers];
  const bannerRows = [];

  (categories || []).forEach(cat => {
    const items = (openRows || []).filter(r => r[catIdx] === cat);
    if (!items.length) return;
    const banner = new Array(headers.length).fill('');
    banner[0] = cat + ' (' + items.length + ' editais)';
    outRows.push(banner);
    bannerRows.push(outRows.length);
    _toHyperlinkRows(items, headers).forEach(r => outRows.push(r));
  });

  sheet.getRange(1, 1, outRows.length, headers.length).setValues(outRows).setWrap(true).setVerticalAlignment('top');
  sheet.getRange(1, 1, 1, headers.length).setBackground('#006B3F').setFontColor('#FFFFFF').setFontWeight('bold');
  sheet.setFrozenRows(1);

  bannerRows.forEach(rn => {
    sheet.getRange(rn, 1, 1, headers.length)
      .setBackground('#004D2C')
      .setFontColor('#FFFFFF')
      .setFontWeight('bold');
  });
}

function _writeResumoTab(ss, payload) {
  let sheet = ss.getSheetByName('Resumo & Alertas');
  if (!sheet) sheet = ss.insertSheet('Resumo & Alertas', 0);
  sheet.clear();

  const st = payload.stats || {};
  const rows = [
    ['PAINEL DE CAPTAÇÃO DE EDITAIS — EMBRAPA AMAZÔNIA OCIDENTAL (MANAUS/AM)', '', ''],
    ['Última sincronização', payload.reference_date || '', payload.generated_at || ''],
    ['', '', ''],
    ['INDICADOR', 'TOTAL', 'OBSERVAÇÃO'],
    ['Editais abertos elegíveis', st.open_count || 0, 'Deduplicados em 3 níveis'],
    ['🚨 PRIORIDADE MÁXIMA (≥ R$ 1 Milhão)', st.high_value_count || 0, 'Ver aba PRIORIDADE >= 1M'],
    ['⚠️ Revisão Alto Valor', st.manual_review_count || 0, 'Ver aba Revisao Alto Valor'],
    ['Urgentes (≤ 15 dias)', st.urgent_count || 0, 'Atenção imediata'],
    ['Encerrados (histórico)', st.closed_count || 0, 'Ver aba Encerrados'],
    ['', '', ''],
    ['CAPDA / SUFRAMA', '', payload.panorama_note || ''],
    ['', '', ''],
    ['FONTE MONITORADA', 'STATUS', 'ITENS / DETALHE'],
  ];

  (payload.source_health || []).forEach(sh => {
    rows.push([
      sh.source_name || sh.source_id,
      String(sh.status || '').toUpperCase(),
      (sh.items_found || 0) + (sh.error_message ? ' — ' + sh.error_message : ' itens'),
    ]);
  });

  sheet.getRange(1, 1, rows.length, 3).setValues(rows).setWrap(true).setVerticalAlignment('middle');
  sheet.getRange(1, 1, 1, 3).setBackground('#004D2C').setFontColor('#FFFFFF').setFontWeight('bold');
  sheet.getRange(4, 1, 1, 3).setBackground('#006B3F').setFontColor('#FFFFFF').setFontWeight('bold');
  sheet.getRange(6, 1, 1, 3).setBackground('#FFF1E6').setFontWeight('bold');
  sheet.getRange(7, 1, 1, 3).setBackground('#FEF9C3');
  sheet.getRange(13, 1, 1, 3).setBackground('#006B3F').setFontColor('#FFFFFF').setFontWeight('bold');
  sheet.setColumnWidth(1, 340);
  sheet.setColumnWidth(2, 130);
  sheet.setColumnWidth(3, 460);
}

function doPost(e) {
  try {
    const payload = JSON.parse((e.postData && e.postData.contents) || '{}');
    const savedToken = PropertiesService.getScriptProperties().getProperty(SHEET_TOKEN_PROPERTY);
    if (savedToken && payload.token !== savedToken) {
      return _jsonResponse({ ok: false, error: 'Token inválido.' });
    }

    const ss = SpreadsheetApp.getActiveSpreadsheet();
    const headers = payload.headers || [];

    _writeResumoTab(ss, payload);
    _writeEditalTab(ss, 'PRIORIDADE >= 1M', headers, payload.priority_1m || [], '#FDE8E8', '#9B1C1C');
    _writeEditalTab(ss, 'Todos Abertos', headers, payload.open_items || [], '#006B3F', '#FFFFFF');
    _writeCategoriaTab(ss, headers, payload.open_items || [], payload.categories || []);
    _writeEditalTab(ss, 'Revisao Alto Valor', headers, payload.manual_review || [], '#FDE8E8', '#9B1C1C');
    _writeEditalTab(ss, 'Encerrados', headers, payload.closed_items || [], '#374151', '#FFFFFF');

    return _jsonResponse({
      ok: true,
      message: 'Planilha atualizada: ' + (payload.open_items || []).length + ' abertos (' + (payload.priority_1m || []).length + ' ≥ R$ 1M).',
    });
  } catch (err) {
    return _jsonResponse({ ok: false, error: String(err) });
  }
}

function criarRascunhoBoletimGmail() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const hvSheet = ss.getSheetByName('PRIORIDADE >= 1M');
  const openSheet = ss.getSheetByName('Todos Abertos');
  if (!openSheet) {
    SpreadsheetApp.getUi().alert('Aba "Todos Abertos" não encontrada. Execute a sincronização primeiro.');
    return;
  }

  const hoje = Utilities.formatDate(new Date(), 'America/Manaus', 'dd/MM/yyyy');
  const hvData = hvSheet && hvSheet.getLastRow() > 1 ? hvSheet.getRange(2, 1, hvSheet.getLastRow() - 1, 22).getValues() : [];
  const openData = openSheet.getLastRow() > 1 ? openSheet.getRange(2, 1, openSheet.getLastRow() - 1, 22).getValues() : [];

  let html = '<div style="font-family:Arial,sans-serif;color:#1f2937;">';
  html += '<div style="background:#006B3F;color:#fff;padding:16px 20px;border-radius:6px;">';
  html += '<h2 style="margin:0;">Boletim de Editais — Embrapa Amazônia Ocidental</h2>';
  html += '<p style="margin:4px 0 0 0;">Atualizado em ' + hoje + ' • ' + openData.length + ' abertos (' + hvData.length + ' ≥ R$ 1M)</p></div>';

  if (hvData.length > 0) {
    html += '<h3 style="color:#9a3412;">🚨 PRIORIDADE MÁXIMA (≥ R$ 1 Milhão)</h3><ul>';
    hvData.forEach(r => {
      html += '<li><strong>' + r[6] + '</strong> (' + r[7] + ') — Valor: ' + r[13] + ' — Prazo: ' + r[3] + ' (' + r[2] + ')</li>';
    });
    html += '</ul>';
  }

  html += '<p>Acesse a planilha completa atualizada: <a href="' + ss.getUrl() + '">' + ss.getName() + '</a></p>';
  html += '<p style="font-size:12px;color:#4b5563;"><em>Este rascunho foi criado automaticamente. Revise os destinatários e links oficiais antes de enviar.</em></p></div>';

  const draft = GmailApp.createDraft('', '[Editais CPAA] Boletim Atualizado — ' + hoje + ' (' + hvData.length + ' ≥ R$ 1M)', '', { htmlBody: html });
  SpreadsheetApp.getUi().alert('Rascunho criado no Gmail com sucesso! (ID: ' + draft.getId() + ')');
}

function formatarTodasAsAbas() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const sheet = ss.getSheetByName('Todos Abertos');
  if (sheet) sheet.setFrozenRows(1);
  SpreadsheetApp.getUi().alert('Formatação verificada.');
}

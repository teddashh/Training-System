// Original cases adapted from the shared TW/US curriculum and content-library/workplace.txt.
// Answer indices stay stable when the learner switches languages.
import { library, tr, type Copy } from './library.ts';

import { lessons, type Lesson } from './lessons.ts';

export type Step = {
  mode: 'inspect' | 'decide' | 'order' | 'apply' | 'recover';
  record: Copy;
  prompt: Copy;
  options: Copy[];
  key: number[];
  effect: Copy;
  coach: Copy;
};
export type Case = {
  slug: string;
  cover: string;
  title: Copy;
  role: Copy;
  summary: Copy;
  lessons: Lesson[];
  steps: Step[];
  recovery: Step;
  lab: {kind: 'lot'} | {
    kind: 'compare';
    title: Copy;
    fields: Copy[];
    records: {label: Copy; values: Copy[]}[];
    tip: Copy;
    task: Copy;
    entries: {field: number; source: number; correction: Copy; label?: Copy}[];
    result: Copy;
  };
};

export const cases: Case[] = [
  {
    ...library['handover'],
    lessons: lessons['handover'],
    lab: {kind:'lot'},
    recovery: {
      mode: 'recover', key: [1],
      record: tr("15:48 / Dock 3\nA loader has moved the twelve held pieces to the truck. It has not left.", "15:48 / 3 號月台\n裝車員已把 12 件待判品推上車，車還沒開。", "15:48 / Muelle 3\nLas doce piezas retenidas están en el camión. Aún no ha salido."),
      prompt: tr("What will you do before closing the dock door?", "關車門前，你要怎麼補救？", "¿Cómo corriges la situación antes de cerrar el muelle?"),
      options: [
        tr("Mark the 12 as returned in the log.", "交班單註記 12 件已退回。", "Marca las 12 como devueltas."),
        tr("Stop dispatch, recover and recount the held pieces, then correct the log.", "暫停發車，移回待驗區並重新清點，核實後更新紀錄。", "Detén la salida, recupera y cuenta las piezas y corrige el registro."),
        tr("Ask the driver to separate the pieces at delivery.", "請司機到客戶現場再分貨。", "Pide al conductor que separe las piezas al llegar."),
      ],
      effect: tr("Dispatch confirms 108 on board and 12 back on shelf 2.", "出貨組確認車上 108 件，待驗架第 2 層放回 12 件。", "Expedición confirma 108 a bordo y 12 de vuelta en el estante 2."),
      coach: tr("A note alone leaves unapproved pieces in transit.", "只改紀錄，未放行的貨還是會被送走。", "Una nota deja las piezas sin aprobar en tránsito."),
    },
    steps: [
      {
        mode: 'inspect', key: [1, 3],
        record: tr('A17  /  15:00\nAssembly total  120\nShipping wants the location and inspection status of every piece.',
          '工單 A17  /  15:00\n組裝總數 120 件\n出貨組要確認每件貨的位置與檢驗狀態。',
          'A17  /  15:00\nTotal montado  120\nExpedición necesita la ubicación y el estado de cada pieza.'),
        prompt: tr('Mark the two entries that account for the full lot.', '點選能核對整批數量的兩筆現場紀錄。', 'Marca los dos registros que explican el lote entero.'),
        options: [
          tr('A17 · Target for tomorrow · 132', 'A17・明日目標 132 件', 'A17 · Meta de mañana · 132'),
          tr('A17 · Cart 3 · 108 accepted', 'A17・3 號推車・驗收合格 108 件', 'A17 · Carro 3 · 108 aceptadas'),
          tr('A71 · Shelf 2 · 12 accepted', 'A71・第 2 層・驗收合格 12 件', 'A71 · Estante 2 · 12 aceptadas'),
          tr('A17 · Shelf 2 · 12 on hold', 'A17・待驗架第 2 層・待判 12 件', 'A17 · Estante 2 · 12 retenidas'),
        ],
        effect: tr('108 + 12 = 120. All pieces located. Only 108 have cleared inspection.', '108 加 12 正好是 120。全數都有下落，目前只有 108 件通過檢驗。', '108 + 12 = 120. Todas localizadas. Solo 108 pasaron el control.'),
        coach: tr('A71 is a different order. A matching quantity alone can hide a mix-up.', 'A71 是另一張工單。只看數量剛好湊滿，會把別批貨混進來。', 'A71 es otra orden. La misma cantidad puede ocultar una mezcla de lotes.'),
      },
      {
        mode: 'decide', key: [2],
        record: tr('15:40  /  Dispatch\n“Can I put 120 on the loading slip for four?”\nQA promised an update at 16:00.',
          '15:40  /  出貨組來電\n「四點的裝車單，我先開 120 件可以嗎？」\n品管說四點會回報。',
          '15:40  /  Expedición\n«¿Anoto 120 en el albarán de las cuatro?»\nCalidad dará noticias a las 16:00.'),
        prompt: tr('What do you tell dispatch?', '你怎麼回覆出貨組？', '¿Qué respondes a expedición?'),
        options: [
          tr('Load all 120 at four.', '四點一到，120 件全上車。', 'Carguen las 120 a las cuatro.'),
          tr('Leave the 12 at the dock with a note.', '把 12 件放到月台，貼張紙條。', 'Dejen las 12 en el muelle con una nota.'),
          tr('List 108. Keep 12 on the hold shelf pending written release.', '先列 108 件。12 件留在待驗架，等品管放行紀錄。', 'Anoten 108. Retengan 12 hasta la autorización escrita.'),
        ],
        effect: tr('Dispatch can plan for 108. The 16:00 call is a check, not a release.', '出貨組可以先安排 108 件。四點是追蹤時間，放行要看紀錄。', 'Expedición puede prever 108. La llamada de las 16:00 solo sirve para consultar.'),
        coach: tr('A held piece on the dock can be loaded by mistake. Keep its physical location aligned with the log.', '待判品一到月台就可能被誤裝。實物位置要跟待驗紀錄一致。', 'Una pieza retenida en el muelle puede acabar en el camión. Respeta la ubicación registrada.'),
      },
      {
        mode: 'order', key: [2, 0, 1],
        record: tr('15:55  /  Shift change\nBoth leads are at the hold shelf. The incoming lead thinks all 120 may ship.',
          '15:55  /  準備交班\n兩位領班站在待驗架前。晚班領班以為 120 件都可以出貨。',
          '15:55  /  Relevo\nAmbos responsables están en el estante. El entrante cree que pueden salir las 120.'),
        prompt: tr('Build the handover in order.', '依序排出交班動作。', 'Ordena el relevo.'),
        options: [
          tr('Ask the incoming lead to repeat the quantities and next check.', '請接班人複述可交數量和下次確認時間。', 'Pide al entrante que repita cantidades y próxima revisión.'),
          tr('Sign the shared log together.', '雙方在同一份交班單簽收。', 'Firmen juntos el registro compartido.'),
          tr('Compare the order and shelf tags together.', '兩人先核對工單與架上標籤。', 'Comparen la orden con las etiquetas.'),
        ],
        effect: tr('The read-back catches the misunderstanding before sign-off.', '接班人複述時，就能在簽收前發現誤會。', 'La repetición permite corregir el error antes de firmar.'),
        coach: tr('A signature cannot correct a wrong count. Verify the labels, then check what the next shift understood.', '簽名無法修正錯誤數量。先核實標籤，再確認對方理解。', 'La firma no corrige el recuento. Coteja las etiquetas y comprueba qué se entendió.'),
      },
      {
        mode: 'apply', key: [1],
        record: tr('16:00  /  QA update\n8 of the 12 pieces released in writing. Four require another test at 17:00. No truck has left.',
          '16:00  /  品管回報\n12 件中有 8 件取得書面放行，另外 4 件要等五點複驗。貨車還沒走。',
          '16:00  /  Calidad\n8 de las 12 autorizadas por escrito. Otras 4 se revisarán a las 17:00. El camión sigue aquí.'),
        prompt: tr('Which entry should the next shift see?', '哪一筆更新能讓晚班直接接手？', '¿Qué anotación sirve al turno entrante?'),
        options: [
          tr('120 ready · close order', '120 件可出，結單', '120 listas · cerrar orden'),
          tr('116 cleared · 4 on shelf 2 · shift lead checks at 17:00 and alerts planning', '116 件合格，4 件留第 2 層。晚班領班五點追蹤並通知生管。', '116 aptas · 4 en estante 2 · el entrante consulta a las 17:00 y avisa a planificación'),
          tr('108 ready · 12 still pending', '108 件合格，12 件待驗', '108 aptas · 12 pendientes'),
        ],
        effect: tr('108 + 8 = 116. The remaining four have a location, owner and next check.', '108 加 8 等於 116。剩下 4 件有位置、負責人和追蹤時間。', '108 + 8 = 116. Las cuatro restantes tienen lugar, responsable y hora.'),
        coach: tr('Update the same log for the eight released units. The other four still need a decision.', '原交班單要補登放行的 8 件，另外 4 件仍待決定。', 'Actualiza el mismo registro con las ocho piezas autorizadas. Las otras cuatro siguen pendientes.'),
      },
    ],
  },
  {
    ...library['payments'],
    lessons: lessons['payments'],
    lab: {
      kind: 'compare',
      title: tr('Compare payment instructions', '比對匯款資料', 'Comparar instrucciones'),
      fields: [tr('Source','來源','Origen'), tr('Call back','回撥分機','Extensión'), tr('Account ending','帳號末四碼','Últimos dígitos')],
      records: [
        {label:tr('Vendor file','供應商主檔','Ficha'), values:[
          tr('Approved in March','三月已核准','Aprobado en marzo'), tr('420','420','420'), tr('•• 5086','•• 5086','•• 5086')]},
        {label:tr('Invoice PDF','發票附件','Factura PDF'), values:[
          tr('Received at 15:42','15:42 收到','Recibida a las 15:42'), tr('240','240','240'), tr('•• 5806','•• 5806','•• 5806')]},
      ],
      tip: tr('Receiving verifies the goods. Who verified the new payment destination?',
        '驗收紀錄能證明收到貨。誰確認過新的收款帳戶？', 'Recepción verifica la mercancía. ¿Quién verificó la cuenta nueva?'),
      task: tr('Prepare a callback while the wire is on hold', '暫停匯款，整理回撥查證單', 'Prepara la llamada con la transferencia detenida'),
      entries: [
        {field:1, source:0, correction:tr('The sender supplied this extension. Use the number approved before the request.',
          '這是來信指定的分機。請查變更前已經核准的聯絡資料。', 'El remitente indicó esta extensión. Usa el número autorizado antes de la solicitud.')},
        {field:2, source:1, label:tr('New account to challenge','待查證的新帳號末四碼','Cuenta nueva por verificar'),
          correction:tr('That is the existing account. Identify the proposed change without updating the vendor file.',
            '這是原帳戶。請找出這次要求變更的帳號，先保留主檔原值。', 'Es la cuenta actual. Identifica el cambio solicitado y conserva la ficha original.')},
      ],
      result: tr('Call extension 420 to check the request for 5806. Keep the wire on hold and record who confirms or denies the change.',
        '撥主檔分機 420 查證改用尾碼 5806 的要求。維持暫停付款，記錄由誰確認或否認異動。',
        'Llama a la extensión 420 para verificar el cambio a 5806. Mantén el pago detenido y registra quién confirma o niega el cambio.'),
    },
    recovery: {
      mode: 'recover', key: [2],
      record: tr("15:47 / Second message\nThe contact you reached says the transfer is urgent. A second invoice now lists the same new bank.", "15:47 / 又一封催款信\n剛才聯絡的人催你立刻匯款，第二張發票也改列同一新帳戶。", "15:47 / Segundo aviso\nTu contacto insiste. Otra factura ya indica la misma cuenta nueva."),
      prompt: tr("How do you contain the exposure?", "怎麼避免兩筆一起匯錯？", "¿Cómo limitas la exposición?"),
      options: [
        tr("Treat the second invoice as proof.", "用第二張發票當佐證。", "Usa la segunda factura como prueba."),
        tr("Approve the smaller transfer as a test.", "先匯較小的一筆測試。", "Envía la cantidad menor como prueba."),
        tr("Freeze the account change, flag both invoices and call extension 420 from the master file.", "凍結帳戶變更，標記兩張發票，改撥原主檔分機 420。", "Bloquea el cambio, marca ambas facturas y llama al 420 del registro original."),
      ],
      effect: tr("The original contact denies the change. Both invoices now need review.", "原窗口否認變更，兩張發票都要複核。", "El contacto original niega el cambio. Revisa ambas facturas."),
      coach: tr("Repeated information from the same source cannot validate a bank change.", "同一來源重複提供的資料無法獨立證實帳戶變更。", "Repetir datos de la misma fuente no valida un cambio bancario."),
    },
    steps: [
      {
        mode: 'inspect', key: [0, 2],
        record: tr("INBOX  /  15:42\nRe: PO 8421 · $18,600\n“We changed banks. Use the new details today. I’m in meetings.”", "收件匣  /  15:42\n回覆採購單 8421・18,600 美元\n「我們換銀行了，今天改匯新帳戶。我正在開會。」", "BUZÓN  /  15:42\nRe: OC 8421 · 18.600 USD\n«Cambiamos de banco. Usa hoy los datos nuevos. Estoy en reuniones»."),
        prompt: tr("Which two details put control of verification in the sender’s hands?", "哪兩個要求會讓寄件人掌握整個查證過程？", "¿Qué dos instrucciones dan al remitente el control de la verificación?"),
        options: [
          tr("“Only call the number on this PDF.”", "「只能打這份 PDF 上的電話。」", "«Llama solo al número del PDF»."),
          tr("The amount matches the purchase order.", "金額與採購單相符。", "El importe coincide con la orden."),
          tr("“Bypass the usual purchasing contact.”", "「不用聯絡平常的採購窗口。」", "«Omite al contacto habitual de compras»."),
          tr("An existing invoice number is quoted.", "信中有原發票號碼。", "Se cita la factura original."),
        ],
        effect: tr("The sender supplies the route and cuts off independent checks. Pause the change.", "寄件人指定聯絡管道又切斷其他查證途徑，先暫停變更。", "El remitente elige el canal e impide contrastarlo. Pausa el cambio."),
        coach: tr("A copied invoice can have perfectly accurate numbers. Trace the source of the callback number.", "複製的發票也可能金額全對。關鍵在於回撥電話從哪裡取得。", "Una factura copiada puede ser exacta. Comprueba el origen del teléfono."),
      },
      {
        mode: 'decide', key: [1],
        record: tr("VENDOR FILE  /  15:46\nMaster record · billing extension 420 · approved in March\nToday’s PDF · extension 240", "供應商主檔  /  15:46\n三月核准的帳務分機 420\n今天附件列的分機 240", "FICHA  /  15:46\nRegistro aprobado en marzo · ext. 420\nPDF de hoy · ext. 240"),
        prompt: tr("Choose your verification channel.", "選擇查證管道。", "Elige un canal para verificar."),
        options: [
          tr("Call 240 and ask for the invoice total.", "打 240，請對方報出發票金額。", "Llama al 240 y pide el importe."),
          tr("Call 420 and ask the authorized contact to describe the change and effective date.", "打主檔的 420，請授權窗口說明變更內容和生效日。", "Llama al 420 y pide al responsable que detalle el cambio y su fecha."),
          tr("Reply in the same thread for written confirmation.", "在原信件串請對方書面確認。", "Pide confirmación escrita en el mismo hilo."),
        ],
        effect: tr("The established contact denies any change. Keep payment on hold.", "原窗口否認有變更，維持暫停付款。", "El contacto habitual niega el cambio. Mantén el bloqueo."),
        coach: tr("The sender could answer both channels. Use the earlier approved record to reach a separate contact.", "來信和新電話可能都由同一人控制。改用事前已核准的主檔查證。", "Ambos canales pueden estar controlados. Usa el registro previamente aprobado."),
      },
      {
        mode: 'order', key: [1, 2, 0],
        record: tr("PAYMENT QUEUE  /  15:50\nTransfer 8421 still pending. You can pause it. Your lead handles fraud reports.", "付款佇列  /  15:50\n8421 尚未匯出。你能暫停交易，主管負責異常通報。", "COLA  /  15:50\nLa orden 8421 sigue pendiente. Puedes detenerla. Tu responsable gestiona las alertas."),
        prompt: tr("Stop the transfer and hand off the evidence.", "依序攔下匯款並交接證據。", "Detén la transferencia y entrega las pruebas en orden."),
        options: [
          tr("Log the verified outcome and case reference in the restricted file.", "將查證結果和案件編號存入限閱紀錄。", "Registra el resultado y la referencia en el expediente restringido."),
          tr("Pause the pending transfer.", "先暫停待匯交易。", "Pausa la transferencia."),
          tr("Alert the payment lead with the original message and transaction ID.", "保留原信，連同交易編號通報付款主管。", "Alerta al responsable con el mensaje original y la referencia."),
        ],
        effect: tr("The transfer is held. The lead has an intact record for follow-up.", "交易已攔下，主管也拿到完整追查資料。", "Transferencia detenida. El responsable dispone del registro íntegro."),
        coach: tr("A pending transfer may clear while you document it. Use your hold authority first, then escalate.", "填紀錄時銀行可能已經放款。先用權限暫停，再通報。", "Mientras documentas, el pago puede salir. Primero detenlo y después avisa."),
      },
      {
        mode: 'apply', key: [2],
        record: tr("FRIDAY  /  09:12\nThe supplier reports another missing payment. A wire to the same account settled yesterday.", "週五  /  09:12\n供應商又反映有一筆帳沒收到。昨天已有一筆匯到同一帳戶。", "VIERNES  /  09:12\nFalta otro pago. Ayer se ejecutó una transferencia a la misma cuenta."),
        prompt: tr("The wire has settled. What changes now?", "錢已匯出，現在要怎麼處理？", "El dinero ya salió. ¿Qué cambia?"),
        options: [
          tr("Wait for the month-end reconciliation.", "等月底對帳再處理。", "Espera a la conciliación mensual."),
          tr("Pay again and delete the disputed entry.", "補匯後刪除有爭議的紀錄。", "Paga otra vez y elimina la entrada dudosa."),
          tr("Alert the lead for bank recovery, preserve the reference and flag other pending transfers.", "立刻通報主管聯絡銀行追款，保留交易編號，查同帳戶待匯款項。", "Avisa al responsable para gestionar la recuperación bancaria, guarda la referencia y señala otros pagos pendientes."),
        ],
        effect: tr("Recovery is time-sensitive. Check related pending payments while the authorized team contacts the bank.", "追款有時效。授權人員聯絡銀行時，同步檢查關聯的待匯款項。", "El tiempo importa. Revisa pagos relacionados mientras el equipo autorizado contacta al banco."),
        coach: tr("A replacement payment leaves the original loss unresolved. Preserve the trail and escalate immediately.", "補匯無法追回原款。保留追查紀錄，立即通報。", "Repetir el pago deja la pérdida sin resolver. Conserva el rastro y avisa de inmediato."),
      },
    ],
  },
  {
    ...library['ai'],
    lessons: lessons['ai'],
    lab: {
      kind: 'compare',
      title: tr('Check the promise', '逐欄核對承諾', 'Revisar la promesa'),
      fields: [tr('Event','動作','Evento'), tr('Certainty','確定程度','Certeza'), tr('Sample','樣品狀態','Muestra')],
      records: [
        {label:tr('Production log','生管原文','Registro'), values:[
          tr('Dispatch · Jul 12','7 月 12 日出貨','Salida · 12 jul'), tr('Estimated','預計','Prevista'), tr('Awaiting approval','尚待確認','Pendiente')]},
        {label:tr('AI draft','AI 草稿','Borrador IA'), values:[
          tr('Arrival · Jul 12','7 月 12 日到貨','Entrega · 12 jul'), tr('Guaranteed','保證','Garantizada'), tr('Approved','已確認','Aprobada')]},
      ],
      tip: tr('Compare the verb and the condition even when the dates match.',
        '兩邊的日期一樣，還要核對動作和前提。', 'Aunque coincidan las fechas, compara el verbo y la condición.'),
      task: tr('Rebuild the customer update from supported claims', '依據紀錄重寫客戶進度通知', 'Reconstruye el aviso con hechos respaldados'),
      entries: [
        {field:0, source:0, correction:tr('Check what happens on July 12. The carrier has supplied no arrival date.',
          '請核對 7 月 12 日的動作。承運商還沒給到貨日。', 'Comprueba qué ocurre el 12 de julio. El transportista aún no ha indicado la entrega.')},
        {field:1, source:0, correction:tr('A guarantee needs a commitment from production. Preserve the original degree of certainty.',
          '要保證時程，必須先有生管承諾。請保留原文的確定程度。', 'Una garantía requiere un compromiso de producción. Conserva la certeza del original.')},
        {field:2, source:0, correction:tr('There is no approval on file. Keep the condition in the reply.',
          '尚未收到核准紀錄。回覆中要保留此前提。', 'No consta aprobación. Conserva la condición en la respuesta.')},
      ],
      result: tr('We expect to dispatch on July 12 if the sample is approved. Customer service will confirm dispatch after approval.',
        '若樣品通過確認，我們預計 7 月 12 日出貨。客服會在核准後確認出貨安排。',
        'Prevemos la salida el 12 jul si se aprueba la muestra. Atención al cliente confirmará la salida tras la aprobación.'),
    },
    recovery: {
      mode: 'recover', key: [0],
      record: tr("10:13 / Input history\nA customer's phone number is visible in the submitted prompt. Only fictional data was allowed.", "10:13 / 輸入紀錄\n你剛送出的提示詞中出現客戶電話，這個工具只允許虛構資料。", "10:13 / Historial\nEl texto enviado contiene el teléfono de un cliente. Solo se admitían datos ficticios."),
      prompt: tr("How do you respond to the unintended disclosure?", "資料已送出，現在怎麼補救？", "¿Cómo respondes a la divulgación accidental?"),
      options: [
        tr("Stop input, note time and data type, report via the approved channel.", "停止輸入，記下時間和資料類型，循核准管道通報。", "Detén el envío, anota hora y tipo de dato y avisa por el canal autorizado."),
        tr("Delete local history and keep working.", "刪掉本機紀錄後照常工作。", "Borra el historial local y continúa."),
        tr("Ask the tool to forget the full phone number by repeating it.", "再貼一次完整電話，要求工具忘記。", "Repite el número para pedir al asistente que lo olvide."),
      ],
      effect: tr("The response team has the context needed to assess exposure without another copy of the number.", "應變人員有足夠線索評估影響，也沒有再複製一次電話。", "El equipo puede evaluar la exposición sin otra copia del número."),
      coach: tr("Local deletion cannot confirm remote deletion. Avoid sending the number again.", "刪除本機歷史無法確認遠端已刪除，也不要再送出電話。", "Borrar el historial local no confirma el borrado remoto. No vuelvas a enviar el número."),
    },
    steps: [
      {
        mode: 'inspect', key: [1, 3],
        record: tr("PRODUCTION  /  7 JUL\nEstimated dispatch July 12, subject to sample approval.\nAI draft below", "生管紀錄  /  7 月 7 日\n客戶確認樣品後，預計 7 月 12 日出貨。\n下方是 AI 草稿。", "PRODUCCIÓN  /  7 JUL\nSalida prevista el 12 de julio, sujeta a aprobación de muestra.\nBorrador de IA"),
        prompt: tr("Highlight the two phrases the source does not support.", "標出兩段沒有依據的說法。", "Marca las dos frases sin respaldo."),
        options: [
          tr("Thank you for your inquiry.", "謝謝您的詢問。", "Gracias por su consulta."),
          tr("We guarantee arrival on July 12.", "保證 7 月 12 日送達。", "Garantizamos la entrega el 12 de julio."),
          tr("We will refer to your sample.", "我們會比對您的樣品。", "Consultaremos su muestra."),
          tr("Your sample has already been approved.", "您的樣品已確認通過。", "Su muestra ya está aprobada."),
        ],
        effect: tr("The draft turned dispatch into arrival and removed a pending condition.", "草稿把出貨改成到貨，還把待確認寫成已確認。", "El texto convirtió salida en entrega y dio por cumplida una condición."),
        coach: tr("Check the verb, certainty and condition separately. A matching date can conceal all three errors.", "要分開看動詞、承諾程度和前提。日期相同也可能三項都錯。", "Revisa verbo, certeza y condición por separado. La fecha puede coincidir y ocultar los tres errores."),
      },
      {
        mode: 'decide', key: [0],
        record: tr("DRAFT TOOL  /  10:12\nOnly fictional details are permitted here. The request contains a name, phone, address and price.", "草稿工具  /  10:12\n這個工具只允許使用虛構資料。原信有姓名、電話、地址和報價。", "ASISTENTE  /  10:12\nSolo admite datos ficticios. El correo incluye nombre, teléfono, dirección y precio."),
        prompt: tr("What do you put into the tool?", "你會送哪段文字給工具？", "¿Qué texto introduces?"),
        options: [
          tr("“Write a conditional dispatch update for Client A using [date].”", "「替甲客戶擬一段有條件的預計出貨通知，日期用〔待填〕。」", "«Redacta un aviso de salida condicional para Cliente A con [fecha]»."),
          tr("Paste the full thread after removing the name.", "刪掉姓名後貼上整串郵件。", "Copia el hilo sin el nombre."),
          tr("Upload a screenshot with the price hidden.", "只遮住報價就上傳截圖。", "Sube una captura ocultando el precio."),
        ],
        effect: tr("A placeholder provides enough context. Reinsert verified details inside the approved workspace.", "用代稱就能交代語境，真實欄位回到核准的工作環境再填。", "Un marcador basta. Repón los datos verificados en el entorno autorizado."),
        coach: tr("Other fields still identify the customer. A screenshot can expose the same data as text.", "其他欄位仍能識別客戶。截圖和文字一樣會外洩資料。", "Otros campos aún identifican al cliente. Una captura también revela datos."),
      },
      {
        mode: 'order', key: [2, 0, 1],
        record: tr("OUTBOX  /  10:24\n“Client A · [date]” remains. The draft cites a freight memo you have not read.", "寄件匣  /  10:24\n草稿還有「甲客戶・〔待填〕」，並引用一份你沒看過的貨運備忘錄。", "SALIDA  /  10:24\nQueda «Cliente A · [fecha]». Se cita una nota de transporte que no has leído."),
        prompt: tr("Get the reply ready for approval.", "依序整理到可以送審的狀態。", "Prepara la respuesta para su aprobación."),
        options: [
          tr("Fill verified fields, then check for leftover placeholders.", "補入已核實資料，再搜尋殘留代稱。", "Rellena los datos verificados y busca marcadores pendientes."),
          tr("Verify recipients and attachment version before submitting for approval.", "核對收件人與附件版次後送審。", "Comprueba destinatarios y versión adjunta y solicita aprobación."),
          tr("Open the source. Remove any unsupported delivery claim.", "開啟原文，刪除查無依據的到貨承諾。", "Abre la fuente. Elimina promesas de entrega sin respaldo."),
        ],
        effect: tr("The reviewer receives a traceable draft and the correct attachment.", "審核人收到有依據的回覆和正確附件。", "La revisión recibe un texto verificable y el adjunto correcto."),
        coach: tr("An invented citation can survive a spelling check. Resolve source claims before finalizing the message.", "拼字檢查抓不到虛構引用。先查證，再定稿。", "El corrector no detecta citas inventadas. Verifica las afirmaciones antes de cerrar el mensaje."),
      },
      {
        mode: 'apply', key: [2],
        record: tr("UPDATED RECORD  /  11:10\nSample approved. Dispatch still estimated July 12. Carrier has not confirmed transit time.", "最新紀錄  /  11:10\n樣品已確認，仍預計 7 月 12 日出貨。承運商尚未確認運送天數。", "ACTUALIZACIÓN  /  11:10\nMuestra aprobada. Salida prevista el 12 de julio. Tránsito sin confirmar."),
        prompt: tr("Which line can you now submit?", "現在可以送審的是哪一句？", "¿Qué frase puedes presentar ahora?"),
        options: [
          tr("Arrival guaranteed July 12.", "保證 7 月 12 日送達。", "Entrega garantizada el 12 de julio."),
          tr("We are still awaiting sample approval.", "仍待您確認樣品。", "Aún esperamos aprobación de muestra."),
          tr("Sample approved. We expect to ship July 12. Arrival is unconfirmed.", "樣品已確認，預計 7 月 12 日出貨。到貨日尚待確認。", "Muestra aprobada. Prevemos enviar el 12 de julio. Entrega sin confirmar."),
        ],
        effect: tr("One condition changed. The carrier still owns the arrival estimate.", "只有樣品狀態改變。到貨時間仍需承運商確認。", "Cambió una condición. La llegada sigue pendiente del transportista."),
        coach: tr("Use the latest record for each fact. Approval of the sample does not guarantee travel time.", "逐項依最新紀錄更新。樣品通過也無法保證運輸時間。", "Actualiza cada hecho. Aprobar la muestra no garantiza el tránsito."),
      },
    ],
  },
  {
    ...library['digital-tools'],
    lessons: lessons['digital-tools'],
    lab: {
      kind: 'compare',
      title: tr('Version history', '打開版本歷程', 'Historial de versiones'),
      fields: [tr('Saved','儲存時間','Hora'), tr('Budget','預算','Presupuesto'), tr('Terms · §4','條款・第 4 條','Cláusula 4')],
      records: [
        {label:tr('v7','v7','v7'), values:[tr('13:40','13:40','13:40'), tr('$8,200','$8,200','8200 USD'),tr('30 days','30 天','30 días')]},
        {label:tr('v8','v8','v8'), values:[tr('14:05','14:05','14:05'), tr('$8,200','$8,200','8200 USD'),tr('Deleted','已刪除','Eliminada')]},
        {label:tr('v9','v9','v9'), values:[tr('14:25','14:25','14:25'), tr('$8,920','$8,920','8920 USD'),tr('Missing','缺漏','Ausente')]},
      ],
      tip: tr('Which changes would you lose by restoring an entire version?',
        '如果整份還原，哪一筆修改會跟著消失？', '¿Qué cambios perderías al restaurar una versión completa?'),
      task: tr('Assemble the change log for v10', '整理 v10 合併紀錄', 'Prepara el registro de cambios de v10'),
      entries: [
        {field:1, source:2, correction:tr('This rolls back the budget. Keep the latest approved amount from 14:25.',
          '這樣會還原舊預算。請保留 14:25 核准的新金額。', 'Esto revierte el presupuesto. Conserva el último importe aprobado a las 14:25.')},
        {field:2, source:0, correction:tr('Clause 4 is absent here. Find the last copy before the 14:05 deletion.',
          '這個版本缺少第 4 條。請往前找到 14:05 刪除前的最後一份條款。', 'Falta la cláusula 4. Busca la última copia anterior al borrado de las 14:05.')},
      ],
      result: tr('v10 retains $8,920 from v9 and restores the 30-day term from v7. Send reviewers the single v10 link.',
        'v10 保留 v9 的 $8,920 預算，從 v7 補回 30 天條款。發送統一的 v10 連結給審稿人。',
        'v10 conserva los 8920 USD de v9 y recupera el plazo de 30 días de v7. Envía un único enlace a v10 para la revisión.'),
    },
    recovery: {
      mode: 'recover', key: [1],
      record: tr("14:38 / Review thread\nOne reviewer is editing v7. Another sees v9. Both have made changes.", "14:38 / 審稿群組\n一人正在改 v7，另一人看的是 v9。兩人都已做了修改。", "14:38 / Revisión\nUna persona edita v7 y otra ve v9. Ambas han hecho cambios."),
      prompt: tr("How do you get the team back to one version?", "怎麼讓大家回到同一版？", "¿Cómo vuelven a una sola versión?"),
      options: [
        tr("Delete every older copy immediately.", "立刻刪掉所有舊副本。", "Elimina todas las copias antiguas."),
        tr("Pause editing, preserve both revisions, compare changes and confirm one shared link.", "暫停編輯，保留兩版並比對差異，確認唯一共用連結。", "Pausa la edición, guarda ambas revisiones, compara y confirma un enlace único."),
        tr("Rename both copies FINAL.", "兩份檔名都加上「最終版」。", "Añade FINAL a los dos nombres."),
      ],
      effect: tr("The team agrees on one working file and can review outstanding differences.", "團隊確認共用的工作檔，也能繼續處理未合併差異。", "El equipo confirma un archivo de trabajo y puede revisar las diferencias."),
      coach: tr("Deleting a copy can remove unique edits. File names do not synchronize versions.", "直接刪檔可能丟失獨有修改，改檔名也無法同步內容。", "Borrar una copia puede perder cambios únicos. El nombre no sincroniza archivos."),
    },
    steps: [
      {
        mode: 'inspect', key: [0, 3],
        record: tr("SHAREPOINT  /  Proposal.docx\nApproved workspace · Project Atlas\nThe owner is leaving on Friday. Four reviewers need to edit.", "SharePoint  /  提案.docx\n核准位置・Atlas 專案小組\n檔案擁有人週五離職。四位審稿人都要能編輯。", "SHAREPOINT  /  Propuesta.docx\nEspacio aprobado · Proyecto Atlas\nEl titular se marcha el viernes. Cuatro revisores necesitan editar."),
        prompt: tr("Pick two settings for a lasting shared draft.", "選出兩項能讓團隊持續協作的設定。", "Elige dos ajustes para mantener la colaboración."),
        options: [
          tr("Location · Atlas team library", "位置・Atlas 小組文件庫", "Ubicación · Biblioteca del equipo Atlas"),
          tr("Location · Owner’s personal OneDrive", "位置・離職同仁的個人 OneDrive", "Ubicación · OneDrive personal del titular"),
          tr("Link · Anyone can edit", "連結・任何人都能編輯", "Vínculo · Cualquiera puede editar"),
          tr("Link · Named reviewers can edit", "連結・指定的審稿人能編輯", "Vínculo · Solo revisores designados pueden editar"),
        ],
        effect: tr("The team keeps custody. Named reviewers work on the same file.", "檔案由團隊保管，四人一起編輯同一份。", "El equipo conserva el archivo y los revisores trabajan en la misma copia."),
        coach: tr("A personal file may become inaccessible. An open edit link lets unintended recipients change the draft.", "個人檔案可能隨帳號停用而失聯，公開編輯連結又讓無關人員有權修改。", "Un archivo personal puede quedar inaccesible. Un vínculo abierto permite cambios ajenos."),
      },
      {
        mode: 'decide', key: [1],
        record: tr("VERSION HISTORY  /  14:30\nv7 · Original terms\nv8 · Terms deleted by mistake\nv9 · Budget corrected", "版本歷程  /  14:30\nv7・有原始條款\nv8・誤刪條款\nv9・修正預算", "HISTORIAL  /  14:30\nv7 · Condiciones originales\nv8 · Borrado accidental\nv9 · Presupuesto corregido"),
        prompt: tr("Restore the terms and keep the new budget.", "找回條款，同時保留新預算。", "Recupera las condiciones y conserva el presupuesto."),
        options: [
          tr("Overwrite the entire draft with v7.", "整份覆蓋回 v7。", "Sustituye todo por v7."),
          tr("Compare v7 with v9 and reinsert only the terms into the current file.", "比對 v7 和 v9，只把缺少的條款補到現行檔案。", "Compara v7 y v9 y repón solo las condiciones en el archivo actual."),
          tr("Keep v9 and send v7 separately.", "保留 v9，再另外寄出 v7。", "Conserva v9 y envía v7 por separado."),
        ],
        effect: tr("The next revision contains both the terms and corrected budget.", "新版本同時保留了條款和修正後的預算。", "La revisión incluye las condiciones y el presupuesto corregido."),
        coach: tr("Restoring the whole file rolls back the budget. Separate attachments leave two competing drafts.", "整份還原會讓預算倒退，分寄附件又產生兩份現行稿。", "Restaurar todo revierte el presupuesto. Dos adjuntos generan versiones rivales."),
      },
      {
        mode: 'order', key: [1, 0, 2],
        record: tr("REVIEW  /  14:45\nOne reviewer has an offline copy with a new clause. The team is still editing online.", "審稿  /  14:45\n一人用離線副本加了新條款，其他人仍在線上編輯。", "REVISIÓN  /  14:45\nUna copia local contiene una cláusula nueva. El equipo sigue editando en línea."),
        prompt: tr("Merge the contribution without replacing anyone’s work.", "依序合併離線修改，避免蓋掉別人的工作。", "Integra la aportación sin sobrescribir cambios."),
        options: [
          tr("Apply only agreed changes to the shared draft.", "只將確認採用的修改補進共用稿。", "Aplica solo los cambios acordados al borrador compartido."),
          tr("Compare the offline copy against the latest team version.", "比對離線副本和小組最新版。", "Compara la copia local con la versión actual."),
          tr("Check the saved revision, then share its working link.", "核對儲存後的版次，再分享共用連結。", "Comprueba la revisión guardada y comparte el vínculo."),
        ],
        effect: tr("Reviewers return to a single document with traceable changes.", "所有人回到同一份文件，後續修改也能追蹤。", "Los revisores vuelven a un único documento con cambios rastreables."),
        coach: tr("Compare first. A blind upload can erase a colleague’s simultaneous edit.", "先比對再合併，直接上傳可能蓋掉同事剛改好的內容。", "Compara antes de subir. Una sustitución puede borrar cambios simultáneos."),
      },
      {
        mode: 'apply', key: [0],
        record: tr("APPROVAL  /  16:00\nThe client may read the signed PDF only. Internal comments are still in the working document.", "簽核  /  16:00\n客戶僅獲准閱讀簽核版 PDF。工作檔內仍有內部批註。", "APROBACIÓN  /  16:00\nEl cliente solo puede leer el PDF firmado. El borrador contiene comentarios internos."),
        prompt: tr("Which artifact and permissions do you send?", "你會送出哪個檔案、給什麼權限？", "¿Qué archivo y permiso compartes?"),
        options: [
          tr("Verified PDF · specified client · view only", "確認過的 PDF・指定客戶・僅供檢視", "PDF verificado · cliente designado · solo lectura"),
          tr("Working document · client · view only", "工作檔・客戶・僅供檢視", "Borrador · cliente · solo lectura"),
          tr("Project folder · anyone with link", "專案資料夾・知道連結的人都能開", "Carpeta del proyecto · cualquiera con vínculo"),
        ],
        effect: tr("The approved file and the audience both match the release decision.", "交付的檔案和對象都符合核准範圍。", "El archivo y los destinatarios coinciden con lo aprobado."),
        coach: tr("Read-only access still reveals content. Inspect the exact file and recipient list before sharing.", "唯讀仍看得到內容。分享前要核對檔案和收件名單。", "La lectura también revela contenido. Revisa archivo y destinatarios."),
      },
    ],
  },
];

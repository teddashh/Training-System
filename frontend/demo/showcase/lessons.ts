import {tr, type Copy, type library} from './library.ts';

export type Lesson = {heading: Copy; method: Copy; example: Copy; takeaway: Copy};

// Each chapter pairs a worked example with the source records in the course.
export const lessons: Record<keyof typeof library, Lesson[]> = {
  handover: [
    {
      heading: tr('Separate assembled units from released units', '分清楚「已組裝」和「可出貨」', 'Distingue las piezas montadas de las autorizadas'),
      method: tr(
        'Read the work order number on the cart and the hold tag before adding either quantity. The production counter advances at assembly. The dispatch count advances only when inspection releases a unit.',
        '交班時先看推車標籤和待驗單的工單號碼，再加總件數。看板在組裝完成時就會累計，出貨單則只能登記品管已放行的數量。',
        'Comprueba la orden del carro y la etiqueta de retención antes de sumar. El contador de producción avanza al montar una pieza. El de expedición solo avanza al liberarla calidad.'),
      example: tr(
        'Set the slider to 108. For A17, cart 3 holds 108 accepted units and shelf 2 holds 12 pending inspection. All 120 are accounted for. The 12 on the shelf cannot ship yet.',
        '把滑桿拉到 108。A17 的 3 號推車上有 108 件合格品，待驗架第 2 層還有 12 件待判品。兩處合計 120 件，數量對得上，待判品仍要留在原位。',
        'Mueve el control a 108. En la orden A17 hay 108 piezas aceptadas en el carro 3 y 12 pendientes en la balda 2. Las 120 están localizadas, pero las 12 deben quedarse allí.'),
      takeaway: tr('Match the work order, location, quantity and inspection status.', '逐筆核對工單、位置、數量和檢驗狀態。', 'Verifica orden, ubicación, cantidad y estado de inspección.'),
    },
    {
      heading: tr('Make the next action explicit', '讓接班人知道下一步找誰', 'Identifica al responsable del siguiente paso'),
      method: tr(
        'Show the incoming lead the hold shelf. Name the person who can release the lot, the time to check back and what to do if that time passes. Ask the lead to repeat the shipping limit.',
        '帶接班領班到待驗架，指明放行權責、回覆時間和逾時處理方式。請接班人複述現在能出多少件，當場確認雙方理解一致。',
        'Muestra la balda al responsable entrante. Indica quién puede liberar las piezas, cuándo consultar y qué hacer si no llega respuesta. Pídele que repita el límite de envío.'),
      example: tr(
        '“Ship up to 108 of A17. QA will check the other 12 at 16:00. If the release is missing, the evening lead calls QA and leaves those 12 on hold.”',
        '「A17 目前最多出 108 件。其餘 12 件等品管 16:00 回覆。時間到了還沒拿到放行單，由晚班領班聯絡品管，這 12 件先別裝車。」',
        '«Envía como máximo 108 de A17. Calidad revisará las otras 12 a las 16:00. Si falta el aviso, el jefe de tarde llamará a calidad y mantendrá retenidas las 12».'),
      takeaway: tr('Record an owner, a check time and the action for a missed update.', '交班單要寫明負責人、追蹤時間和逾時處理。', 'Anota responsable, hora de control y acción en caso de retraso.'),
    },
    {
      heading: tr('Update both counts after a partial release', '部分放行時，合格與待判要一起更新', 'Actualiza ambos saldos tras una liberación parcial'),
      method: tr(
        'Match the signed release to the work order and affected units. Move just that quantity from hold to accepted. Keep the original total and record the author, time and release reference.',
        '收到放行單，核對工單和適用範圍。從待判欄扣掉本次放行數，同時加到合格欄。保留原始總數、異動人員、時間和放行單號，讓下一班可回查。',
        'Coteja la autorización firmada con la orden y las piezas. Resta solo esa cantidad de las retenidas y súmala a las aceptadas. Conserva el total, el autor, la hora y la referencia.'),
      example: tr(
        'At 16:00 QA releases eight. Move the control to 8. Dispatch can now plan for 116. The four awaiting retest stay on shelf 2. Tell dispatch and ask them to confirm the new limit.',
        '16:00 品管放行 8 件，請把滑桿移到 8。合格變成 116 件，另 4 件留在待驗架第 2 層等複驗。通知出貨組，請對方複述更新後的上限。',
        'A las 16:00 calidad libera ocho. Mueve el control a 8. Expedición puede contar con 116. Las cuatro pendientes siguen en la balda 2. Confirma el nuevo límite con expedición.'),
      takeaway: tr('Accepted plus held must still equal the original lot.', '更新後再驗算一次，合格加待判應等於原批總數。', 'La suma de aceptadas y retenidas debe seguir dando el lote original.'),
    },
  ],
  payments: [
    {
      heading: tr('Read the bank change separately from the invoice', '驗收與變更收款帳戶要分開查核', 'Separa el cambio bancario de la factura'),
      method: tr(
        'In this company, receiving confirms delivery and accounts payable verifies where the money goes. Compare the request with the approved supplier record. A sender can copy a real purchase order into an altered invoice.',
        '這間公司的收貨人員確認貨物，應付帳款人員另行查證收款對象。請拿核准過的供應商主檔比對變更要求。即使附件上的採購單號正確，收款資料仍可能被改過。',
        'En esta empresa, recepción confirma la entrega y cuentas por pagar verifica el destino del dinero. Compara la solicitud con la ficha aprobada. Una factura alterada puede incluir una orden real.'),
      example: tr(
        'Switch between the two records. The master file shows extension 420 and account 5086. The PDF shows 240 and 5806. Both the payment destination and the proposed verification route changed.',
        '切換兩份紀錄。主檔是分機 420、帳號末四碼 5086，附件卻是 240 和 5806。對方同時改了收款帳戶和查證管道，先暫停這筆付款。',
        'Alterna entre los registros. La ficha indica extensión 420 y cuenta 5086. El PDF indica 240 y 5806. Han cambiado tanto el destino como el canal propuesto para verificarlo.'),
      takeaway: tr('Compare the account and callback details against an approved record.', '用已核准的主檔比對帳號與回撥資料。', 'Contrasta la cuenta y el contacto con la ficha aprobada.'),
    },
    {
      heading: tr('Verify through an independent channel', '用原本就信任的管道回撥', 'Verifica por un canal independiente'),
      method: tr(
        'Keep the payment on hold. Obtain a number from the existing supplier file. Ask the authorized contact to describe the change without reading the proposed details to them. A reply in the same email thread shares the same risk.',
        '維持暫停付款，從既有主檔取得電話。請有權確認的窗口主動說明異動內容，避免先念出新帳號讓對方只回答「對」。回覆原信仍會回到同一個信箱。',
        'Mantén el pago en espera. Usa el número de la ficha anterior y pide al contacto autorizado que explique el cambio sin adelantarle los datos nuevos. Responder al mismo hilo mantiene el riesgo.'),
      example: tr(
        'The 420 contact is unavailable at 15:50. Record the unsuccessful call and notify the payment approver of the delay. Do not let a 16:00 cutoff stand in for verification.',
        '15:50 撥分機 420 沒人接。記下回撥時間和結果，告知付款主管可能延遲。即使快到 16:00 截止時間，也不能省略查證。',
        'A las 15:50 nadie contesta en la extensión 420. Registra el intento y avisa del retraso al responsable. El límite de las 16:00 no sustituye la verificación.'),
      takeaway: tr('Hold the transfer until an authorized contact confirms independently.', '獨立查證完成前，先保留付款。', 'Mantén el pago detenido hasta obtener una confirmación independiente.'),
    },
    {
      heading: tr('Keep a record the next reviewer can verify', '留下覆核人可以查證的紀錄', 'Deja pruebas para una segunda revisión'),
      method: tr(
        'Record the source of the number, who answered, when and what they confirmed. Route verified changes through the company’s second approver before releasing a payment. If the change is denied, preserve the request and flag other pending items for that supplier.',
        '記下電話來源、接聽人、時間及確認內容。依本案例的雙人覆核程序，主檔異動要經第二人核准才能付款。若供應商否認變更，保留原信並一併檢查該供應商其他待付款項。',
        'Anota el origen del número, la persona, la hora y lo confirmado. En este caso otra persona debe aprobar el cambio antes del pago. Si el proveedor lo niega, conserva la solicitud y revisa sus demás pagos pendientes.'),
      example: tr(
        '“15:55 · Master file, ext. 420. Supplier controller denies any change. Two invoices on hold. Original request attached to the incident record. Payment lead notified.”',
        '「15:55 依主檔回撥 420，供應商財務主管否認異動。兩筆發票均暫停付款，原信已附於通報紀錄，已通知付款主管。」',
        '«15:55 · Ficha, ext. 420. El responsable financiero niega el cambio. Dos pagos retenidos. Solicitud original adjunta a la incidencia. Responsable avisado».'),
      takeaway: tr('Document the callback outcome and the independent approval.', '留存回撥結果和第二人覆核紀錄。', 'Registra el resultado y la aprobación independiente.'),
    },
  ],
  ai: [
    {
      heading: tr('Check the event behind the date', '同一個日期，出貨和到貨差在哪裡？', 'Comprueba el evento asociado a la fecha'),
      method: tr(
        'Treat a generated customer reply as a draft. Put the production record beside it and compare the event, level of certainty and outstanding condition. Only the source owner can confirm a change.',
        '把 AI 客戶回信當作待審稿，打開生管原文逐項核對動作、確定程度和未滿足的條件。只有負責該項資料的部門能確認異動。',
        'Trata la respuesta generada como un borrador. Compárala con el registro de producción punto por punto. Revisa el evento, la certeza y las condiciones pendientes con el área responsable.'),
      example: tr(
        'Switch to the AI draft. July 12 appears in both records. Dispatch became arrival, an estimate became a guarantee and a pending sample became approved. The new sentence changes three commitments.',
        '切換到 AI 草稿。兩份文件都寫 7 月 12 日，但「出貨」變成「到貨」、「預計」變成「保證」、「樣品待確認」也變成「已確認」。一句話就多了三項未經核准的承諾。',
        'Abre el borrador. Ambos indican el 12 de julio, pero salida pasó a ser llegada, una previsión se volvió garantía y la muestra pendiente figura aprobada. Hay tres cambios de sentido.'),
      takeaway: tr('Check each verb, qualifier and condition against the dated source.', '依有日期的原始紀錄核對動詞、語氣與條件。', 'Contrasta cada verbo, matiz y condición con la fuente fechada.'),
    },
    {
      heading: tr('Draft with only the information needed', '先移除不必交給工具的資料', 'Redacta solo con los datos necesarios'),
      method: tr(
        'The writing tool in this exercise accepts fictional data only. Remove identifying details before using it. If real data was submitted, stop, preserve the incident reference and follow the internal reporting procedure.',
        '本案例的寫作工具只允許虛構資料。請先整理一份不含客戶資料的範例，姓名、電話和內部訂單編號都不要送出。若已誤傳，停止使用、保留事件編號並依公司流程通報。',
        'La herramienta de este caso solo admite datos ficticios. Retira nombres, teléfonos y pedidos reales antes de usarla. Si ya enviaste datos, detente, conserva la referencia y sigue el proceso interno de aviso.'),
      example: tr(
        '“Write a brief update for [customer]. Dispatch is estimated for [date] if the sample is approved. Keep the condition explicit.” Insert approved details later in the internal system.',
        '「替［客戶］撰寫進度通知。樣品核准後，預計［日期］出貨。請保留前提。」取得草稿後，回到公司系統再填入核准的資料。',
        '«Redacta una actualización para [cliente]. Se prevé la salida el [fecha] si se aprueba la muestra. Conserva la condición». Completa los datos aprobados en el sistema interno.'),
      takeaway: tr('Use placeholders in the draft and restore details in the approved workspace.', '草稿使用代稱，回到核准的工作區再補資料。', 'Usa marcadores y completa los datos en el entorno autorizado.'),
    },
    {
      heading: tr('Write a reply you can support', '寫出有依據的客戶回覆', 'Redacta una respuesta con respaldo'),
      method: tr(
        'Separate what is confirmed from what depends on another decision. Name who will follow up. If approval arrives, update only that fact. A sample approval does not establish the carrier’s delivery date.',
        '把已確認事項和有條件的預估分開寫，再說明由誰追蹤。收到樣品核准通知時，只更新這項事實。承運商的到貨日還需要另一份依據。',
        'Distingue los hechos confirmados de las previsiones y asigna el seguimiento. Si llega la aprobación de la muestra, actualiza solo ese dato. La fecha de entrega requiere confirmación del transportista.'),
      example: tr(
        '“We expect to dispatch on July 12 if the sample is approved. We will confirm dispatch after approval and share the delivery estimate when the carrier provides it.”',
        '「若樣品通過確認，我們預計 7 月 12 日出貨。客服會在核准後確認出貨安排，取得承運商預估時程後再通知您到貨日。」',
        '«Prevemos enviar el 12 de julio si se aprueba la muestra. Confirmaremos la salida tras la aprobación y comunicaremos la llegada estimada cuando la facilite el transportista».'),
      takeaway: tr('Keep conditions visible and assign the next update to a person.', '保留條件，明確指定下次更新的負責人。', 'Mantén visibles las condiciones y asigna el seguimiento.'),
    },
  ],
  'digital-tools': [
    {
      heading: tr('Find the authoritative working file', '認出團隊正在維護的主檔', 'Localiza el archivo de referencia'),
      method: tr(
        'Follow the team workspace link and check its owner and version history. A filename ending in “final” cannot tell you who approved it. Use a team-owned location so the file survives a change of staff.',
        '從團隊工作區的固定連結進入，核對擁有者和版本歷程。檔名寫「最終版」看不出誰核准過。主檔放在團隊管理的位置，人員交接時才不會失去存取權。',
        'Sigue el enlace del espacio del equipo y consulta el propietario y el historial. Un nombre como «final» no identifica al aprobador. Un espacio del equipo conserva el acceso aunque alguien se marche.'),
      example: tr(
        'Compare v7, v8 and v9. Section 4 disappeared in v8. The budget increased from $8,200 to $8,920 in v9. Restoring v7 in full would undo a valid $720 change.',
        '依序查看 v7、v8、v9。第 4 條從 v8 開始消失，v9 又把預算從 8,200 元改為 8,920 元。整份還原 v7 會連正確的 720 元調整一起蓋掉。',
        'Compara v7, v8 y v9. La cláusula 4 desapareció en v8. El presupuesto pasó de 8200 a 8920 USD en v9. Restaurar v7 completa borraría un ajuste válido de 720 USD.'),
      takeaway: tr('Confirm the team link and trace the last valid change to each field.', '確認團隊主檔，逐欄找出最後一次有效修改。', 'Confirma el enlace común y localiza el último cambio válido de cada campo.'),
    },
    {
      heading: tr('Recover one clause without rolling back the budget', '只補回缺漏條款，保留新預算', 'Recupera una cláusula sin revertir el presupuesto'),
      method: tr(
        'Keep the current file open for editing and open the historical version read-only. Copy the missing section into the current file. Compare references and totals with the owners before saving a new version.',
        '保留目前的編輯檔，另以唯讀方式開啟舊版。把缺漏段落補進現行版本，請條款負責人與預算負責人分別核對引用和總額，再儲存新版本。',
        'Mantén abierto el archivo actual y consulta la versión anterior en modo lectura. Copia la sección perdida al archivo actual. Pide a los responsables que validen referencias e importes antes de guardar.'),
      example: tr(
        'Log the merge as “v10 · Section 4 restored from v7, 30 days. Budget retained from v9, $8,920.” Send one link to v10 and ask reviewers to stop editing the attachments.',
        '異動摘要可寫「v10 · 第 4 條沿用 v7 的 30 天，預算保留 v9 的 8,920 元」。把 v10 連結發給審稿人，請大家停止修改郵件附件。',
        'Registra «v10 · Cláusula 4 recuperada de v7, 30 días. Presupuesto de v9 conservado, 8920 USD». Envía el enlace a v10 y pide dejar de editar los adjuntos.'),
      takeaway: tr('Merge into the current file and document both source versions.', '合併到現行主檔，留下兩個來源版本。', 'Integra en el archivo actual y registra ambas versiones de origen.'),
    },
    {
      heading: tr('Separate internal review from client delivery', '內部共編和客戶交付分開處理', 'Separa la revisión interna de la entrega al cliente'),
      method: tr(
        'Review permissions on both the file and its folder. In this project only the approved PDF may leave the team. Check the exported pages for comments and draft annotations, then verify access from the recipient’s perspective.',
        '同時核對檔案與上層資料夾的權限。本專案只有核准的 PDF 能對外提供。逐頁檢查匯出檔是否殘留註解或修訂痕跡，再以收件者權限確認可見範圍。',
        'Revisa permisos del archivo y de la carpeta. En este proyecto solo se entrega el PDF aprobado. Comprueba que no incluya comentarios ni marcas y verifica el acceso desde la perspectiva del destinatario.'),
      example: tr(
        'Give the named client view access to the approved PDF. Record the version, recipient and reviewer in the delivery log. Keep the editable file and review thread inside the team.',
        '指定客戶只能檢視核准 PDF。交付紀錄寫下版本、收件者和覆核人，團隊內保留可編輯的主檔與審稿討論。',
        'Da acceso de lectura al PDF aprobado al cliente indicado. Registra versión, destinatario y revisor. Conserva el documento editable y la conversación dentro del equipo.'),
      takeaway: tr('Verify the approved artifact, named recipient and read-only access.', '交付前確認核准檔、指定收件人和唯讀權限。', 'Verifica archivo aprobado, destinatario y acceso de lectura.'),
    },
  ],
};

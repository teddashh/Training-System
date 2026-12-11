/* IBM i CL TEMPLATE. Review README.md first; substitute reviewed IFS folder. */
/* Run staging.sql once to create this isolated library and tables. */
/* Run CLRPFM for EACH table on EACH batch, even when its CSV has zero rows. */
/* Run CPYFRMIMPF only for files with manifest rows > 0. */
/* Stop on any error and do not MERGE partially loaded data. */

/* exam_catalog.csv: clear, then SKIP the copy command when rows = 0. */
CLRPFM FILE(TRNIMPORT/TRNEXAM)
CHGATR OBJ('/training-import/reviewed-batch/exam_catalog.csv') +
       ATR(*CCSID) VALUE(1208)
CPYFRMIMPF FROMSTMF('/training-import/reviewed-batch/exam_catalog.csv') +
           TOFILE(TRNIMPORT/TRNEXAM) MBROPT(*ADD) +
           FROMCCSID(*FILE) TOCCSID(*FILE) DTAFMT(*DLM) +
           RCDDLM(*CRLF) STRDLM(*DBLQUOTE) STRESCCHR(*STRDLM) +
           FLDDLM(',') RMVBLANK(*NONE) RMVCOLNAM(*YES) +
           STMFLEN(32766) ERRLVL(0)

/* training_catalog.csv: clear, then SKIP the copy command when rows = 0. */
CLRPFM FILE(TRNIMPORT/TRNCOURSE)
CHGATR OBJ('/training-import/reviewed-batch/training_catalog.csv') +
       ATR(*CCSID) VALUE(1208)
CPYFRMIMPF FROMSTMF('/training-import/reviewed-batch/training_catalog.csv') +
           TOFILE(TRNIMPORT/TRNCOURSE) MBROPT(*ADD) +
           FROMCCSID(*FILE) TOCCSID(*FILE) DTAFMT(*DLM) +
           RCDDLM(*CRLF) STRDLM(*DBLQUOTE) STRESCCHR(*STRDLM) +
           FLDDLM(',') RMVBLANK(*NONE) RMVCOLNAM(*YES) +
           STMFLEN(32766) ERRLVL(0)

/* exam_versions.csv: clear, then SKIP the copy command when rows = 0. */
CLRPFM FILE(TRNIMPORT/TRNEXVER)
CHGATR OBJ('/training-import/reviewed-batch/exam_versions.csv') +
       ATR(*CCSID) VALUE(1208)
CPYFRMIMPF FROMSTMF('/training-import/reviewed-batch/exam_versions.csv') +
           TOFILE(TRNIMPORT/TRNEXVER) MBROPT(*ADD) +
           FROMCCSID(*FILE) TOCCSID(*FILE) DTAFMT(*DLM) +
           RCDDLM(*CRLF) STRDLM(*DBLQUOTE) STRESCCHR(*STRDLM) +
           FLDDLM(',') RMVBLANK(*NONE) RMVCOLNAM(*YES) +
           STMFLEN(32766) ERRLVL(0)

/* training_versions.csv: clear, then SKIP the copy command when rows = 0. */
CLRPFM FILE(TRNIMPORT/TRNCRVER)
CHGATR OBJ('/training-import/reviewed-batch/training_versions.csv') +
       ATR(*CCSID) VALUE(1208)
CPYFRMIMPF FROMSTMF('/training-import/reviewed-batch/training_versions.csv') +
           TOFILE(TRNIMPORT/TRNCRVER) MBROPT(*ADD) +
           FROMCCSID(*FILE) TOCCSID(*FILE) DTAFMT(*DLM) +
           RCDDLM(*CRLF) STRDLM(*DBLQUOTE) STRESCCHR(*STRDLM) +
           FLDDLM(',') RMVBLANK(*NONE) RMVCOLNAM(*YES) +
           STMFLEN(32766) ERRLVL(0)

/* exam_training.csv: clear, then SKIP the copy command when rows = 0. */
CLRPFM FILE(TRNIMPORT/TRNLINK)
CHGATR OBJ('/training-import/reviewed-batch/exam_training.csv') +
       ATR(*CCSID) VALUE(1208)
CPYFRMIMPF FROMSTMF('/training-import/reviewed-batch/exam_training.csv') +
           TOFILE(TRNIMPORT/TRNLINK) MBROPT(*ADD) +
           FROMCCSID(*FILE) TOCCSID(*FILE) DTAFMT(*DLM) +
           RCDDLM(*CRLF) STRDLM(*DBLQUOTE) STRESCCHR(*STRDLM) +
           FLDDLM(',') RMVBLANK(*NONE) RMVCOLNAM(*YES) +
           STMFLEN(32766) ERRLVL(0)

/* results.csv: clear, then SKIP the copy command when rows = 0. */
CLRPFM FILE(TRNIMPORT/TRNRESULT)
CHGATR OBJ('/training-import/reviewed-batch/results.csv') +
       ATR(*CCSID) VALUE(1208)
CPYFRMIMPF FROMSTMF('/training-import/reviewed-batch/results.csv') +
           TOFILE(TRNIMPORT/TRNRESULT) MBROPT(*ADD) +
           FROMCCSID(*FILE) TOCCSID(*FILE) DTAFMT(*DLM) +
           RCDDLM(*CRLF) STRDLM(*DBLQUOTE) STRESCCHR(*STRDLM) +
           FLDDLM(',') RMVBLANK(*NONE) RMVCOLNAM(*YES) +
           STMFLEN(32766) ERRLVL(0)

/* identity_rejects.csv: clear, then SKIP the copy command when rows = 0. */
CLRPFM FILE(TRNIMPORT/TRNREJECT)
CHGATR OBJ('/training-import/reviewed-batch/identity_rejects.csv') +
       ATR(*CCSID) VALUE(1208)
CPYFRMIMPF FROMSTMF('/training-import/reviewed-batch/identity_rejects.csv') +
           TOFILE(TRNIMPORT/TRNREJECT) MBROPT(*ADD) +
           FROMCCSID(*FILE) TOCCSID(*FILE) DTAFMT(*DLM) +
           RCDDLM(*CRLF) STRDLM(*DBLQUOTE) STRESCCHR(*STRDLM) +
           FLDDLM(',') RMVBLANK(*NONE) RMVCOLNAM(*YES) +
           STMFLEN(32766) ERRLVL(0)

/* withdrawn_results.csv: clear, then SKIP the copy command when rows = 0. */
CLRPFM FILE(TRNIMPORT/TRNWITHDR)
CHGATR OBJ('/training-import/reviewed-batch/withdrawn_results.csv') +
       ATR(*CCSID) VALUE(1208)
CPYFRMIMPF FROMSTMF('/training-import/reviewed-batch/withdrawn_results.csv') +
           TOFILE(TRNIMPORT/TRNWITHDR) MBROPT(*ADD) +
           FROMCCSID(*FILE) TOCCSID(*FILE) DTAFMT(*DLM) +
           RCDDLM(*CRLF) STRDLM(*DBLQUOTE) STRESCCHR(*STRDLM) +
           FLDDLM(',') RMVBLANK(*NONE) RMVCOLNAM(*YES) +
           STMFLEN(32766) ERRLVL(0)

import test from 'node:test';
import assert from 'node:assert/strict';
import {mkdtempSync,readdirSync,rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {Writable} from 'node:stream';
import {pdfjsAssets} from '../pdfjsAssets.ts';
test('PDF assets copy all required directories to the configured output',()=>{
  const root=mkdtempSync(join(tmpdir(),'pdf-assets-'));
  try{
    const plugin=pdfjsAssets();
    (plugin.configResolved as Function)({root,base:'/training/',build:{outDir:'dist'}});
    (plugin.closeBundle as Function)();
    for(const folder of ['cmaps','standard_fonts','wasm'])assert.ok(readdirSync(join(root,'dist/pdfjs',folder)).length>0);
  }finally{rmSync(root,{recursive:true,force:true});}
});
test('development serves PDF assets at the mounted base and declines traversal',async()=>{
  const plugin=pdfjsAssets();let middleware:Function=()=>{};
  (plugin.configResolved as Function)({root:tmpdir(),base:'/training/',build:{outDir:'unused'}});
  (plugin.configureServer as Function)({middlewares:{use:(fn:Function)=>{middleware=fn;}}});
  for(const [asset,expected] of [
    ['standard_fonts/LiberationSans-Regular.ttf','application/octet-stream'],
    ['wasm/openjpeg.wasm','application/wasm'],
    ['wasm/openjpeg_nowasm_fallback.js','text/javascript'],
  ]) {
    const chunks:Buffer[]=[];let type='';
    const response=Object.assign(new Writable({write(chunk,_encoding,callback){chunks.push(chunk);callback();}}),{setHeader:(_name:string,value:string)=>{type=value;}});
    await new Promise<void>((resolve,reject)=>{
      response.on('finish',resolve);response.on('error',reject);
      middleware({url:'/training/pdfjs/'+asset},response,reject);
    });
    assert.equal(type,expected);assert.ok(Buffer.concat(chunks).length>1000);
  }
  for(const url of ['/pdfjs/standard_fonts/LiberationSans-Regular.ttf','/training/pdfjs/wasm/../../package.json']){
    let declined=false;middleware({url},{},()=>{declined=true;});assert.equal(declined,true);
  }
});

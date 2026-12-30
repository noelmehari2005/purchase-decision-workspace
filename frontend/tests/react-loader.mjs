// Local TSX renderer for focused result-contract tests; no browser behavior claims.
import {registerHooks} from 'node:module'
import {readFileSync,existsSync} from 'node:fs'
import ts from 'typescript'
registerHooks({
  resolve(specifier,context,next){
    try{return next(specifier,context)}catch(error){
      if(specifier.startsWith('.')&&context.parentURL){for(const ext of ['.tsx','.ts']){const url=new URL(specifier+ext,context.parentURL);if(existsSync(url))return next(url.href,context)}}
      throw error
    }
  },
  load(url,context,next){if(url.endsWith('.tsx'))return {format:'module',shortCircuit:true,source:ts.transpileModule(readFileSync(new URL(url),'utf8'),{compilerOptions:{module:ts.ModuleKind.ESNext,target:ts.ScriptTarget.ES2022,jsx:ts.JsxEmit.ReactJSX}}).outputText};return next(url,context)}
})

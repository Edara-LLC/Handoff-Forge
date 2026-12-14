import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';
import type { PreviewServer, ViteDevServer } from 'vite'
import { readArchive } from './src/studio/archive.server.ts'

function localEvidence({middlewares}: ViteDevServer | PreviewServer) {
  middlewares.use((req,res,next)=>{
    if(req.url!=='/local/studio-evidence') return next()
    const host=req.headers.host
    if(req.method!=='GET' || !['127.0.0.1','::1','::ffff:127.0.0.1'].includes(req.socket.remoteAddress ?? '') ||
       !host || !/^(127\.0\.0\.1|localhost)(:\d+)?$/.test(host) ||
       (req.headers.origin && req.headers.origin!=='http://'+host) ||
       (req.headers['sec-fetch-site'] && req.headers['sec-fetch-site']!=='same-origin')){
      res.writeHead(403).end()
      return
    }
    try{
      const body=JSON.stringify(readArchive())
      res.writeHead(200,{'Content-Type':'application/json; charset=utf-8','Cache-Control':'no-store','Cross-Origin-Resource-Policy':'same-origin'}).end(body)
    }catch{
      res.writeHead(503).end('Local archive missing or inconsistent')
    }
  })
}
export default defineConfig({
  plugins:[react(),{name:'local-studio-evidence',configureServer:localEvidence,configurePreviewServer:localEvidence}],
  server:{host:'127.0.0.1',port:5173,strictPort:true},
  build:{outDir:'dist-competition'},
  test:{environment:'jsdom',setupFiles:['./src/test/setup.ts'],css:false}
})


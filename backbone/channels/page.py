"""The web page."""

PAGE = """<!doctype html><meta charset="utf-8"><title>Ask</title><meta name="viewport" content="width=device-width">
<style>body{font:16px system-ui;max-width:42rem;margin:2rem auto;padding:0 1rem}textarea,input{width:100%;font:inherit;box-sizing:border-box;margin:.3rem 0}
pre{white-space:pre-wrap;background:#8881;padding:1rem;border-radius:.5rem}</style>
<h1>Ask</h1><label>Access key<input id="k" type="password"></label><label>Question<textarea id="q" rows="3"></textarea></label>
<button id="go">Ask</button><pre id="a" aria-live="polite"></pre>
<script>go.onclick=async()=>{a.textContent='Working...';try{const r=await fetch('ask',{method:'POST',headers:{'Content-Type':'application/json',Authorization:'Bearer '+k.value},
body:JSON.stringify({question:q.value})});const d=await r.json();a.dataset.raw=JSON.stringify(d);
a.textContent=d.status==='answered'?(typeof d.output==='string'?d.output:JSON.stringify(d.output,null,2))+'\\n\\nEvidence: '+d.evidence.map(e=>e.ref+(e.text?': '+e.text:'')).join('; '):d.status+': '+(d.reason||d.error||'')}catch(e){a.textContent='error: the server could not be asked'}}</script>"""

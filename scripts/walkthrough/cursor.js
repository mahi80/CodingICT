
(()=>{ if(window.__cur) return; window.__cur=1;
 const c=document.createElement('div'); c.id='__cur';
 c.style.cssText='position:fixed;left:-40px;top:-40px;width:26px;height:26px;z-index:2147483647;pointer-events:none;transition:none';
 c.innerHTML='<svg width="26" height="26" viewBox="0 0 24 24"><path d="M4 2l15 9-6.5 1.6L9.6 19z" fill="#13262a" stroke="#fff" stroke-width="1.6" stroke-linejoin="round"/></svg>';
 const add=()=>document.documentElement.appendChild(c); if(document.documentElement) add(); else document.addEventListener('DOMContentLoaded',add);
 addEventListener('mousemove',e=>{c.style.left=e.clientX-4+'px';c.style.top=e.clientY-2+'px'},true);
 addEventListener('mousedown',e=>{const r=document.createElement('div');
  r.style.cssText=`position:fixed;left:${e.clientX-18}px;top:${e.clientY-18}px;width:36px;height:36px;border-radius:50%;border:3px solid #f6d34a;z-index:2147483646;pointer-events:none;transition:transform .45s ease-out,opacity .45s ease-out`;
  document.documentElement.appendChild(r); requestAnimationFrame(()=>{r.style.transform='scale(1.9)';r.style.opacity='0'}); setTimeout(()=>r.remove(),520)},true);
})();

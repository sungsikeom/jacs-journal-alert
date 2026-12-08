// Manual, read-only inspection in a normally opened publisher tab.
(() => {
  if (location.hash !== "#rsc-probe") return;
  if (!/^\/(?:sc\/|en\/content\/articlelanding\/|content\/articlelanding\/)/i.test(location.pathname)) return;
  if (document.getElementById("journal-rsc-probe")) return;
  const button=document.createElement("button");
  button.id="journal-rsc-probe";
  button.textContent="RSC 구조 진단 (읽기 전용)";
  button.style.cssText="position:fixed;top:12px;right:12px;z-index:2147483647;background:white;color:#123;border:2px solid #246;padding:10px;border-radius:6px;cursor:pointer;font:14px Arial";
  document.body.appendChild(button);
  const clean=v=>String(v||"").replace(/\s+/g," ").trim();
  const doiOf=v=>{
    const m=String(v||"").match(/(?:10\.1039\/|\/sc\/|\/)([a-z]\dsc\d+[a-z])(?=[/?#\s]|$)/i);
    return m?"10.1039/"+m[1].toLowerCase():"";
  };
  const publicHref=a=>{
    try { const u=new URL(a.href); if(!["pubs.rsc.org","doi.org"].includes(u.hostname))return "";
      u.hash="";for(const k of [...u.searchParams.keys()])if(/token|session|auth|key|code/i.test(k))u.searchParams.delete(k);
      return u.toString();
    }catch{return "";}
  };
  button.addEventListener("click",()=>{
    const all=[...document.querySelectorAll("a[href]")];
    const body=clean(document.body.innerText);
    if(/checking your browser|verify you are human|security check|just a moment|잠시만 기다리십시오|access denied/i.test(document.title+" "+body.slice(0,300))){
      button.textContent="접근 미확인: 진단 중단";return;
    }
    const byDoi=new Map();
    for(const a of all){
      const href=publicHref(a);const doi=doiOf(href);
      if(!doi)continue;
      let item=a.closest(".sr-list,.al-article-items,.article-item,.issue-item,article,li")||a.parentElement;
      for(let p=item,i=0;p&&i<6;p=p.parentElement,i++){
        const t=clean(p.innerText);
        if(t.length>50&&t.length<1600&&/published|open access|edge article|review article|perspective/i.test(t)){item=p;break;}
      }
      const title=clean((a.closest("h1,h2,h3,h4,h5")||a.querySelector("h1,h2,h3,h4,h5"))?.innerText||a.innerText);
      const row={doi,href,title,container:String(item?.className||""),text:clean(item?.innerText).slice(0,700),
        dates:[...(item?.querySelectorAll("time,[class*='date']")||[])].slice(0,6).map(e=>({text:clean(e.innerText),datetime:e.getAttribute("datetime"),class:String(e.className)}))};
      if(!byDoi.has(doi)||title.length>byDoi.get(doi).title.length)byDoi.set(doi,row);
    }
    const navigation=all.filter(a=>a.rel==="next"||/next|advance articles|latest articles|all issues|published issues|current issue|search results/i.test(clean(a.innerText))||/\/sc\/issue\/|\/sc\/search-results|[?&]page=/.test(a.href))
      .map(a=>({text:clean(a.innerText).slice(0,100),href:publicHref(a),rel:a.rel,class:String(a.className)})).filter(a=>a.href).slice(0,60);
    const meta=[...document.querySelectorAll("meta[name],meta[property]")].filter(e=>/citation_(?:doi|title|publication_date|date|journal_title)|article:published_time/i.test(e.name||e.getAttribute("property")||"")).map(e=>({name:e.name||e.getAttribute("property"),content:e.content}));
    const data={url:location.origin+location.pathname,title:document.title,doi_count:byDoi.size,samples:[...byDoi.values()].slice(0,8),navigation,meta,
      date_labels:[...document.querySelectorAll("time,[class*='date'],[class*='pagination']")].map(e=>clean(e.innerText)).filter(t=>t&&t.length<120).slice(0,30)};
    const url=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)+"\n"],{type:"application/json"}));
    const link=document.createElement("a");link.href=url;link.download="rsc-browser-probe-"+Date.now()+".json";link.click();setTimeout(()=>URL.revokeObjectURL(url),10000);
    button.textContent="진단 저장 완료 · DOI "+byDoi.size;
  });
})();

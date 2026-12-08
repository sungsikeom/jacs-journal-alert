// Read only: require a labelled publication date in article history, never date order.
(async()=>{
  if(location.hash!=="#rsc-detail"||!location.pathname.startsWith("/sc/article/"))return;
  const clean=s=>String(s||"").replace(/\s+/g," ").trim();
  const meta=n=>document.querySelector('meta[name="'+n+'"]')?.content||"";
  const dateRx=/\b(\d{1,2})\s+(January|February|March|April|May|June|July|August|September|October|November|December)\s+(20\d{2})\b/i;
  function iso(s){
    const m=clean(s).match(dateRx);if(!m)return null;
    const month="january february march april may june july august september october november december".split(" ").indexOf(m[2].toLowerCase())+1;
    return [m[3],String(month).padStart(2,"0"),m[1].padStart(2,"0")].join("-");
  }
  const labelRx=/^(?:first\s+published(?:\s+online)?|published(?:\s+online)?|online\s+publication(?:\s+date)?|publication\s+date)\s*:?\s*$/i;
  const panel=document.createElement("div");panel.style.cssText="position:fixed;bottom:16px;right:16px;z-index:2147483647;background:white;color:#123;border:2px solid #246;padding:12px;font:14px Arial";document.body.append(panel);
  const set=s=>panel.textContent="RSC date audit: "+s;
  function read(){
    const evidence=[],matches=[];
    for(const el of document.querySelectorAll(".pubhistory-date,.wi-date")){
      const dateText=clean(el.textContent),d=iso(dateText);if(!d)continue;
      const contexts=[];
      let p=el;
      for(let i=0;p&&i<4;i++,p=p.parentElement){
        const t=clean(p.textContent);
        if(t.length<=500)contexts.push({class:String(p.className||""),text:t});
        if(i===0)continue;
        const allDates=[...t.matchAll(new RegExp(dateRx.source,"gi"))];
        if(allDates.length!==1)continue;
        const label=clean(t.replace(allDates[0][0],""));
        if(labelRx.test(label)){
          // wi-date alone is not sufficient; must be the matching article history field.
          if(el.matches(".pubhistory-date")||p.closest("[class*='pubhistory'],[class*='article-history']")){
            matches.push({date:d,label,context:t});break;
          }
        }
      }
      evidence.push({date:d,class:String(el.className),contexts});
    }
    const dates=[...new Set(matches.map(m=>m.date))];
    return {doi:meta("citation_doi").toLowerCase(),journal:meta("citation_journal_title"),title:meta("citation_title"),issue_meta:meta("citation_publication_date"),published_date:dates.length===1?dates[0]:null,matches,evidence,url:location.origin+location.pathname};
  }
  try{
    set("reading article history");
    let row;
    for(let i=0;i<20;i++){row=read();if(row.doi&&row.evidence.length)break;await new Promise(r=>setTimeout(r,1000));}
    const answer=await new Promise((resolve,reject)=>chrome.runtime.sendMessage({type:"rsc-detail",payload:row},r=>{
      if(chrome.runtime.lastError)reject(Error(chrome.runtime.lastError.message));else if(!r?.ok)reject(Error(r?.error||"Receiver unavailable"));else resolve(r.payload);
    }));
    if(answer.done){set(answer.message||"finished");return;}
    if(!/^https:\/\/doi\.org\/10\.1039\/[a-z]\dsc\d+[a-z]#rsc-detail$/i.test(answer.next))throw Error("Invalid next DOI");
    set("next article");setTimeout(()=>location.replace(answer.next),5000);
  }catch(e){set(e.message);}
})();

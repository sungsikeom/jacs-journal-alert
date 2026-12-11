// Read-only RSC scan: online dates and issue dates are deliberately separate.
// Silverchair puts the access indicator beside (or inside) the heading link.
function readRscTitleNode(node, root = node) {
  if (node.nodeType === 3) return node.nodeValue;
  if (node.nodeType !== 1) return "";
  if (node !== root) {
    const marker = ["class", "title", "aria-label", "data-original-title"]
      .map(key => node.getAttribute(key) || "").join(" ");
    const label = (node.textContent || "").trim();
    if (/^(?:open access|free access|free to read)$/i.test(label) &&
        (/access|free|availability|badge|icon|tooltip|sr-only|visually-hidden/i.test(marker) ||
         (node.localName === "span" && !marker.trim()))) return "";
    if (/^(?:open access|free access)$/i.test(node.getAttribute("aria-label") || "") ||
        /^(?:open access|free access)$/i.test(node.getAttribute("title") || "")) return "";
  }
  return Array.from(node.childNodes, child => readRscTitleNode(child, root)).join("");
}

function rscArticleTitle(card, links) {
  const prefix = /^view article titled,?\s+/i;
  const linkLabel = a => a.getAttribute("aria-label") || a.getAttribute("title") || "";
  const labelled = links.find(a => prefix.test(linkLabel(a)) || prefix.test(a.textContent.trim()));
  const heading = card.querySelector(".al-title,.sri-title,h2,h3,h4,h5");
  const element = heading?.querySelector("a[href]") || labelled || heading;
  if (!element) return "";
  const text = readRscTitleNode(element).trim().replace(prefix, "").trim();
  if (text) return text;
  // Accessible names may include sibling UI text. Only accept an unambiguous
  // name from an otherwise empty title link, never the full card's innerText.
  const fallback = labelled && linkLabel(labelled).replace(prefix, "").trim();
  return fallback && !/\s(?:open access|free access)$/i.test(fallback) ? fallback : "";
}

async function runRscAudit() {
  if(location.hash!=="#rsc-audit")return;
  // A stale marked tab or extension reload is not permission to start a scan.
  const askReceiver=action=>new Promise(resolve=>chrome.runtime.sendMessage({type:"rsc-audit",action},r=>{
    if(chrome.runtime.lastError)resolve(false);
    else resolve(r?.ok&&r.payload?.active===true);
  }));
  const active=await askReceiver("active");
  if(!active)return;
  const activityMonitor=setInterval(()=>{
    askReceiver("status").then(isActive=>{if(!isActive)clearInterval(activityMonitor);});
  },15000);
  if(document.getElementById("journal-rsc-active-audit"))return;
  const base="https://pubs.rsc.org";
  const browse=base+"/sc/issue/browse-by-year";
  const clean=s=>String(s||"").replace(/\s+/g," ").trim();
  const plain=s=>clean(new DOMParser().parseFromString(String(s||""),"text/html").body.textContent);
  const doiOf=s=>String(s||"").match(/10\.1039\/[a-z]\dsc\d+[a-z](?=[/?#\s]|$)/i)?.[0].toLowerCase()||"";
  const iso=s=>{
    const m=clean(s).match(/^(\d{1,2})\s+(January|February|March|April|May|June|July|August|September|October|November|December)\s+(20\d{2})$/i);
    if(!m)return null;
    return [m[3],"january february march april may june july august september october november december".split(" ").indexOf(m[2].toLowerCase())+1,m[1]].map(v=>String(v).padStart(2,"0")).join("-");
  };
  const status=document.createElement("div");
  status.id="journal-rsc-active-audit";
  status.style.cssText="position:fixed;bottom:16px;right:16px;z-index:2147483647;background:white;color:#123;border:2px solid #246;padding:12px;border-radius:8px;font:14px Arial";
  document.body.append(status);
  const set=s=>status.textContent="RSC read-only audit: "+s;
  const send=(action,payload)=>new Promise((resolve,reject)=>chrome.runtime.sendMessage({type:"rsc-audit",action,payload},r=>{
    if(chrome.runtime.lastError)reject(Error(chrome.runtime.lastError.message));
    else if(!r?.ok)reject(Error(r?.error||"Receiver unavailable"));
    else resolve(r.payload);
  }));
  function read(){
    const anchors=[...document.querySelectorAll("a[href]")];
    const cards=[...document.querySelectorAll(".al-article-items")].filter(c=>!c.parentElement?.closest(".al-article-items"));
    const rows=[],unresolved=[],excluded=[];
    for(const c of cards){
      const links=[...c.querySelectorAll("a[href]")];
      const dois=[...new Set(links.map(a=>doiOf(a.href)).filter(Boolean))];
      const allText=clean(c.innerText);
      const title=plain(rscArticleTitle(c,links));
      if(/^(?:front cover|back cover|inside front cover|inside back cover|contents list)$/i.test(title)||/^(?:front cover|back cover|inside front cover|inside back cover|contents list)\s+Open Access\b/i.test(allText)){
        excluded.push({title:title||allText.slice(0,70),doi:dois[0]||null});continue;
      }
      if(dois.length!==1||!title||/^10\.1039\/|^https?:|^open the pdf/i.test(title)){
        unresolved.push({dois,title,text:allText.slice(0,160)});continue;
      }
      const online=iso(c.querySelector(".sri-date.al-pub-date")?.textContent);
      rows.push({doi:dois[0],title,published_date:online});
    }
    const dates=[...new Set([...document.querySelectorAll("time,[class*='date']")].map(e=>iso(e.textContent)).filter(Boolean))];
    const prev=anchors.find(a=>/^previous issue$/i.test(clean(a.textContent)));
    const issueLinks=anchors.map(a=>{try{return new URL(a.href)}catch{return null}}).filter(u=>u?.origin===base&&/^\/sc\/issue\/\d+\/\d+\/?$/.test(u.pathname)).map(u=>u.origin+u.pathname.replace(/\/$/,""));
    const yearLinks=anchors.filter(a=>/^20\d{2}$/.test(clean(a.textContent))).map(a=>{
      try { const u=new URL(a.href); if(u.origin!==base||!u.pathname.startsWith("/sc/"))return null; u.hash=""; return {year:clean(a.textContent),url:u.href}; } catch {return null;}
    }).filter(Boolean);
    return {cards:cards.length,rows,unresolved,excluded,dates,previous:prev?.href||null,issueLinks:[...new Set(issueLinks)],yearLinks};
  }
  try{
    const kind=/\/latest-articles\/?$/.test(location.pathname)?"latest":/^\/sc\/issue\/\d+\/\d+\/?$/.test(location.pathname)?"issue":/^\/sc\//.test(location.pathname)?"browse":null;
    if(!kind)throw Error("Unexpected RSC page "+location.pathname);
    set("reading "+kind);
    let raw,last="",stable=0;
    // Allow the ordinary browser to finish a temporary publisher interstitial.
    // Never interact with or bypass a publisher verification challenge.
    const deadline=Date.now()+90000;
    let challengeSeen=false;
    while(Date.now()<deadline){
      if(/not found|access denied|forbidden/i.test(document.title))throw Error("Publisher page unavailable: "+document.title);
      if(/security check|just a moment|잠시만 기다리십시오|verify you are human|checking your browser/i.test(document.title)){
        challengeSeen=true;stable=0;last="";
        set("Waiting for normal publisher access; manual verification may be required");
        await new Promise(r=>setTimeout(r,2000));continue;
      }
      raw=read();
      const ready=kind==="browse"?(raw.issueLinks.length>0||raw.yearLinks.length>0):raw.cards>0;
      const sig=ready?JSON.stringify(raw):"";
      stable=sig&&sig===last?stable+1:0;last=sig;
      if(stable>=2)break;
      await new Promise(r=>setTimeout(r,1000));
    }
    if(stable<2)throw Error(challengeSeen?"Publisher verification did not complete; manual access required":"Page did not stabilize: "+kind);
    if(kind!=="browse"&&(raw.unresolved.length||!raw.rows.length))throw Error("Unresolved card(s): "+JSON.stringify(raw.unresolved.slice(0,3)));
    if(kind==="latest"&&raw.rows.some(r=>!r.published_date))throw Error("Latest article missing exact date.");
    if(kind==="issue"&&raw.dates.length!==1)throw Error("Issue date ambiguous: "+JSON.stringify(raw.dates));
    const answer=await send("batch",{kind,url:location.origin+location.pathname+location.search,title:document.title,...raw});
    if(answer.done){set("complete; local diagnostic only");return;}
    if(!answer.next||!answer.next.startsWith(base+"/sc/"))throw Error("Invalid next page");
    set("moving to "+answer.next);
    setTimeout(()=>{const u=new URL(answer.next);u.hash="rsc-audit";location.replace(u.toString());},3500);
  }catch(e){
    set(e.message);
    await send("error",{url:location.origin+location.pathname,message:e.message}).catch(()=>{});
  }
}

// This listener also exists on the unmarked page reached after normal RSC
// sign-in. Only the extension page owning this run may resume its own tab.
chrome.runtime.onMessage.addListener((message, sender, reply) => {
  if (message?.type !== "resume-owned-rsc-audit") return;
  const controller = chrome.runtime.getURL("rsc-window.html") + "#";
  if (sender.id !== chrome.runtime.id || !sender.url?.startsWith(controller) ||
      location.origin !== "https://pubs.rsc.org" || location.hash ||
      location.href !== message.expected || !location.pathname.startsWith("/sc/")) return;
  const articlePage = document.querySelector(".al-article-items");
  const issueIndex = location.pathname.includes("browse") &&
    document.querySelector('a[href*="/sc/issue/"]');
  if (!articlePage && !issueIndex) { reply({status:"waiting"}); return; }
  // Reuse the current document after the publisher's redirect. The direct
  // call starts collection even though changing only a fragment does not
  // trigger a fresh declarative content-script injection.
  history.replaceState(history.state, "", location.href + "#rsc-audit");
  reply({status:"resumed"});
  runRscAudit().catch(console.warn);
});
runRscAudit().catch(console.warn);

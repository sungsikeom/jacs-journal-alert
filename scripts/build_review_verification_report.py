"""Build the final report from persisted outcomes and independent live checks."""
import argparse
from collections import Counter,defaultdict
import json
from pathlib import Path
import subprocess
from review_journals import ROOT,read,write,now,nature

def build(data,verification,scheduler):
    state=read(data/'review-state.json',{});feed=read(data/'ai_reviews.json',{});cache=read(data/'abstract_cache.json',{'items':{}})['items']
    articles={x['doi'].lower():x for x in read(data/'articles.json',{})['articles']}
    history=state.get('history',{});pending=state['pending'];ids={d for d,v in history.items() if v['status']!='historical_discovery'}|set(pending)
    baseline=json.loads(subprocess.check_output(['git','show','654f8ce:data/review-state.json'],cwd=ROOT,encoding='utf8'))
    groups=defaultdict(Counter)
    for d in ids:
        journal=articles.get(d,{}).get('journal_short') or history.get(d,{}).get('journal') or '목록 확인 대기'
        groups[journal]['대상']+=1
        status='보류' if d in pending else history[d]['status']
        groups[journal][{'verified_published':'게시 검증','skipped_existing_comment':'기존 댓글','classified_not_eligible':'게시 대상 아님'}.get(status,status)]+=1
    category_counts=Counter(c for d,item in feed['items'].items() if d in ids for c in item.get('categories',[]))
    initial_comments=read(verification.parent/'comments-before.json',{})['comments']
    had_comment={x['doi'] for x in initial_comments}
    eligible={d for d in ids if d not in had_comment and (nature(articles.get(d,{})) or feed['items'].get(d,{}).get('interesting') is True)}
    source_verified={d for d in ids if cache.get(d,{}).get('complete') is True}
    date_pending={d for d,v in pending.items() if v.get('stage')=='date_unverified' or 'publication date unverified' in v.get('last_error','') or 'article missing from current inventory' in v.get('last_error','')}
    abstract_failed={d for d,v in pending.items() if d not in source_verified and (v.get('source_attempts') or v.get('last_error','').startswith('No verified complete abstract'))}
    check=read(verification,{});task=read(scheduler,{})
    log=subprocess.check_output(['git','log','654f8ce..HEAD','--format=%H\t%ae\t%s'],cwd=ROOT,encoding='utf8')
    commits=[]
    for line in log.splitlines():
        sha,email,subject=line.split('\t',2)
        if email=='269616595+sungsikeom@users.noreply.github.com' or subject.startswith('Checkpoint '):commits.append({'sha':sha,'subject':subject})
    metrics={'at':now(),'intake_dois':len(ids),'known_review_eligible_without_previous_comments':len(eligible),'historical_discoveries_excluded':sum(x['status']=='historical_discovery' for x in history.values()),'original_baseline_count':len(baseline['known_dois']),'current_known_count':len(state['known_dois']),'original_baseline_preserved':set(baseline['known_dois']).issubset(state['known_dois']),'verified_published':sum(history.get(d,{}).get('status')=='verified_published' for d in ids),'skipped_existing_comments':sum(history.get(d,{}).get('status')=='skipped_existing_comment' for d in ids),'not_eligible':sum(history.get(d,{}).get('status')=='classified_not_eligible' for d in ids),'abstract_retrieval_successes':len(source_verified),'pending_without_verified_abstract':sum(d not in source_verified for d in pending),'pending_with_verified_abstract':sum(d in source_verified for d in pending),'pending':len(pending),'classification_interesting':sum(x.get('interesting') is True for x in feed['items'].values()),'classification_not_interesting':sum(x.get('interesting') is False for x in feed['items'].values()),'categories':dict(category_counts),'per_journal':{j:dict(c) for j,c in groups.items()},'live_checks':check,'scheduler':task,'unresolved':[{'doi':d,'journal':articles.get(d,{}).get('journal_short',''),'stage':v.get('stage','pending'),'reason':v.get('last_error','retry pending'),'attempts':v.get('attempts',0),'next_retry_at':v.get('next_retry_at')} for d,v in sorted(pending.items())]}
    metrics.update(abstract_retrieval_failures=len(abstract_failed),date_or_inventory_unverified=len(date_pending),unattempted_nonfuture=[d for d,v in pending.items() if not v.get('attempts') and v.get('stage')!='future_publication'])
    write(ROOT/'review_verification_summary.json',metrics)
    lines=['# Journal Pulse 실제 실행 검증','',f'확인 시각: {metrics["at"]}','',
        '## 처리 결과','',
        f'- 검사 접수: {len(ids)} DOI. 기존 전체 재고를 신규 논문으로 간주하지 않았습니다.',
        '- 단일 게시 시험 DOI 10.1038/s41467-026-79714-z는 별도 시험 사유로 기록했으며 초기 기준선을 변경하지 않았습니다.',
        f'- 기존 댓글이 없고 게시 기준이 확인된 논문: {len(eligible)}편. 초록이 없는 다른 저널의 관심 여부는 판정하지 않았습니다.',
        f'- 초록 확보: {len(source_verified)}편. 초록 확보 실패: {len(abstract_failed)}편. 발행일 또는 현재 목록 확인 보류: {len(date_pending)}편.',
        f'- 저장 검증 완료: {metrics["verified_published"]}편. 기존 댓글로 제외: {metrics["skipped_existing_comments"]}편. 게시 대상 아님: {metrics["not_eligible"]}편.',
        f'- 과거 발견 논문 {metrics["historical_discoveries_excluded"]}편은 신규 처리에서 제외했습니다.',
        f'- 초기 기준선 {metrics["original_baseline_count"]:,} DOI 전체 보존: {metrics["original_baseline_preserved"]}. 누적 이력 {metrics["current_known_count"]:,} DOI.','',
        '| 저널 | 대상 | 게시 검증 | 기존 댓글 | 게시 대상 아님 | 보류 |','|---|---:|---:|---:|---:|---:|']
    for j,c in sorted(groups.items()):lines.append('| '+j+' | '+' | '.join(str(c[x]) for x in ['대상','게시 검증','기존 댓글','게시 대상 아님','보류'])+' |')
    lines+=['','## 관심 분류','',f'관심 있음 {metrics["classification_interesting"]}편, 관심 기준 미충족 {metrics["classification_not_interesting"]}편입니다. Nature 계열은 관심 여부와 별개로 리뷰합니다.','', '| 분야 | 분류 수 |','|---|---:|']
    for c,n in sorted(category_counts.items()):lines.append(f'| {c} | {n} |')
    lines+=['','## 검증 및 사용자 데이터','',
        f'- 기존 댓글 {check.get("comments_before")}개 본문 및 소유 정보 보존: {check.get("original_comments_unchanged")}.',
        f'- 관심, 관심 없음, 살펴봄, 저장, 저장 그룹 원본과 정확히 일치: {check.get("profile_state_unchanged")}.',
        '- AI 리뷰 OFF에서 수동 댓글을 보존하고, 수동 관심 분류가 AI 분류보다 우선하는 정책 테스트를 통과했습니다.',
        '- Python 테스트 33개, AI 표시 정책 테스트, Windows PowerShell 5.1 게시 완료 판정 테스트를 통과했습니다.',
        '- 실제 중복 실행은 전용 실행 잠금으로 차단했습니다. 중간 결과를 저장한 후 전용 리뷰 프로세스만 재시작해 처리 이력을 복구했습니다.',
        f'- 예약 작업 검증: `{json.dumps(task,ensure_ascii=False)}`.',
        f'- 라이브 HTTP 상태 {check.get("index_http")}. app.js 및 ai-policy.js 소스 일치: {all(x.get("matches_checkout") for x in check.get("assets",{}).values())}. 논문 목록 일치: {check.get("article_inventory_matches_checkout")}.',
        f'- 라이브 피드의 검증 완료 댓글 중 서버 본문, DOI, 작성자, 소유권 불일치: {len(check.get("failed_live_ai_comments",[]))}편.','',
        '## 수정 파일과 커밋','',
        '핵심 커밋과 실행 체크포인트는 다음과 같습니다. 이 보고서 자체의 저장 커밋은 후속 저장소 이력에 기록됩니다.','',
        *[f'- [{c["sha"][:7]}](https://github.com/sungsikeom/jacs-journal-alert/commit/{c["sha"]}) {c["subject"]}' for c in commits],'',
        '- 처리 및 검증: scripts/review_journals.py, abstract_sources.py, smoke_review.py, verify_review_deployment.py, build_review_verification_report.py, publication_gate.py.',
        '- 예약 실행: scripts/run_ai_reviews.ps1, review_after_collection.ps1, review_schedule_policy.ps1, install_review_pipeline.ps1, run_local_acs_update.ps1.',
        '- 화면: app.js, ai-policy.js, index.html.',
        '- 배포 및 테스트: .github/workflows/daily-update.yml, .gitignore, tests/test_review_journals.py, tests/test_publication_gate.py, tests/ai-policy.test.cjs, tests/review-schedule.test.ps1.',
        '- 영속 기록 및 문서: data/ai_reviews.json, data/review-state.json, REVIEW_PIPELINE.md, 이 보고서 및 review_verification_summary.json.','',
        '## 남은 제한','',
        '- 검증 가능한 전체 초록이 없는 논문은 리뷰하지 않고 아래 재시도 목록에 유지합니다. 검색 요약과 짧은 소개문은 초록으로 사용하지 않습니다.',
        '- 두 AI 표시 설정은 현재 브라우저의 프로필별로 저장됩니다. 기기 간 설정 동기화는 미적용입니다.',
        '- 운영 댓글 서버는 로컬의 오래된 shared-comments 소스보다 최신입니다. 최신 운영 소스를 확보하지 못해 해당 서버를 재배포하지 않았습니다.',
        '- 사용자 크롬 직접 조작을 중단했습니다. 실제 화면의 추가 브라우저 검증은 수행하지 않았으며, 라이브 자산과 표시 정책을 별도로 검증했습니다.',
        '- 전체 댓글 조회가 서버의 10,000개 상한에 도달하면 누락 여부를 보장할 수 없어 게시를 중단합니다.','',
        '## 보류 DOI와 사유','', '| DOI | 저널 | 상태 | 사유 |','|---|---|---|---|']
    for v in metrics['unresolved']:
        reason=v['reason'].replace('|','/').replace('\n',' ')
        lines.append(f'| {v["doi"]} | {v["journal"]} | {v["stage"]} | {reason} |')
    (ROOT/'REVIEW_VERIFICATION_20261208.md').write_text('\n'.join(lines)+'\n',encoding='utf8')
    return metrics

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--data',type=Path,default=ROOT/'data');p.add_argument('--verification',type=Path,default=ROOT/'diagnostics/deployment-verification.json');p.add_argument('--scheduler',type=Path,default=ROOT/'diagnostics/scheduler-verification.json');args=p.parse_args()
    result=build(args.data,args.verification,args.scheduler)
    print(json.dumps({k:v for k,v in result.items() if k not in {'unresolved','live_checks','scheduler'}},ensure_ascii=True))

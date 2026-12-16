(() => {
  const $=id=>document.getElementById(id);
  const api=(...args)=>window.LotConsole.api(...args);
  const labels={OPEN:"검사 중",CLOSED:"검사 마감",PENDING:"미판정",HOLD:"보류",REJECTED:"출하 불가",RELEASED:"출하 승인"};
  let epoch=0,sequence=0,user=null,lines=[];
  let timer;
  const notice=(text,error=false)=>{$("lines-status").textContent=text;$("lines-status").classList.toggle("error",error);};
  function selectors(){
    for(const id of ["lot-line","lot-line-change"]){
      const select=$(id),value=select.value;select.replaceChildren(new Option("미지정",""));
      for(const line of lines.filter(item=>item.can_manage))select.append(new Option(`${line.organization_name} / ${line.name}`,line.id));
      if([...select.options].some(option=>option.value===value))select.value=value;
    }
  }
  async function load(){
    if(!user)return;const current=epoch,request=++sequence;
    notice("생산 라인 전체 조회 중…");let items=[],after=0;
    try{
      do{
        const result=await api(`/production-lines?after_id=${after}`);
        if(current!==epoch||request!==sequence)return;
        items.push(...result.items);after=result.next_after;
      }while(after!==null);
      lines=items;selectors();$("lines-overview").replaceChildren();
      for(const line of lines){
        const card=document.createElement("section");card.className="card production-line-card";
        const heading=document.createElement("h3");heading.textContent=`${line.name} · ${line.code}`;
        const organization=document.createElement("p");organization.className="hint";organization.textContent=line.organization_name;
        const summary=document.createElement("p");summary.textContent=`양품 ${line.counts.normal} · 불량 ${line.counts.defect} · 검토 대기 ${line.counts.pending} · 확정 ${line.counts.completed}/${line.target_count} (${line.progress_percent}%)`;
        const progress=document.createElement("progress");progress.max=100;progress.value=line.progress_percent;progress.setAttribute("aria-label",`${line.name} 확정 검사 진행률`);
        const table=document.createElement("table");table.className="workspace-table";
        const header=table.createTHead().insertRow();
        for(const title of ["Lot","진행 / 출하","양품 / 불량 / 대기","검사 건수 (확정 / 목표)"]){const th=document.createElement("th");th.scope="col";th.textContent=title;header.append(th);}
        const body=table.createTBody();
        for(const lot of line.lots){
          const row=body.insertRow(),button=document.createElement("button");button.type="button";button.className="secondary";button.textContent=`${lot.code} · ${lot.name}`;
          button.addEventListener("click",()=>window.dispatchEvent(new CustomEvent("lot-open-detail",{detail:{lotId:lot.id}})));
          row.insertCell().append(button);row.insertCell().textContent=`${labels[lot.state] || lot.state} / ${labels[lot.shipment] || lot.shipment}`;
          row.insertCell().textContent=`${lot.counts.normal} / ${lot.counts.defect} / ${lot.counts.pending}`;
          row.insertCell().textContent=`${lot.counts.completed} / ${lot.target_count}`;
        }
        if(!line.lots.length){const cell=body.insertRow().insertCell();cell.colSpan=4;cell.textContent="현재 계정에 배정된 Lot이 없습니다.";}
        const scroll=document.createElement("div");scroll.className="workspace-table-scroll";scroll.append(table);
        card.append(heading,organization,summary,progress,scroll);$("lines-overview").append(card);
      }
      notice(lines.length ? `생산 라인 ${lines.length}개 표시 · 현재 계정의 배정·소유 Lot 범위` : "조회 가능한 생산 라인이 없습니다. 관리자가 라인을 등록하고 Lot을 연결하세요.");
    }catch(error){if(current===epoch&&request===sequence){$("lines-overview").replaceChildren();notice(error.message,true);}}
  }
  async function organizations(){
    const current=epoch;
    try{
      const data=await api('/production-lines/organizations');if(current!==epoch)return;
      $("line-organization").replaceChildren(new Option("개인 작업장 조직",""));
      for(const item of data.items)$("line-organization").append(new Option(item.name,item.id));
      if(data.items.length)$("line-organization").value=data.items[0].id;
    }catch(error){if(current===epoch)notice(error.message,true);}
  }
  $("line-create").addEventListener("submit",async event=>{
    event.preventDefault();const form=event.currentTarget,button=form.querySelector('button[type="submit"]'),current=epoch;
    button.disabled=true;
    try{
      await api('/production-lines',window.LotConsole.json('POST',{
        code:form.elements.code.value.trim(),name:form.elements.name.value.trim(),
        organization_id:Number(form.elements.organization_id.value)||null,
        create_personal_organization:form.elements.create_personal_organization.checked,
      }));
      if(current!==epoch)return;form.reset();await organizations();await load();
    }catch(error){if(current===epoch)notice(error.message,true);}
    finally{if(current===epoch)button.disabled=false;}
  });
  $("lines-refresh").addEventListener('click',load);
  window.addEventListener('session-ready',event=>{user=event.detail;$("line-create").hidden=user?.role!=="admin";$("line-bootstrap-label").hidden=!user?.platform_admin;organizations();load();});
  window.addEventListener('console-session-reset',()=>{
    clearTimeout(timer);
    timer=undefined;
    epoch++;sequence++;user=null;lines=[];$("lines-overview").replaceChildren();$("line-create").reset();$("line-create").hidden=true;selectors();notice("");});
  window.addEventListener('console-tab-changed',event=>{if(event.detail.name==='lines')load();});
  window.addEventListener('lot-inspection-saved',()=>{
    if(!user)return;
    const current=epoch;

    clearTimeout(timer);
    timer=setTimeout(()=>{
      timer=undefined;
      if(!user||current!==epoch)return;
      load();
    },600);
  });
  window.addEventListener('lots-updated',()=>{if(user)load();});
})();

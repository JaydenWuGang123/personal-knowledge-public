(function () {
  'use strict';

  var data = null;
  var view = 'cards';
  var selected = '';
  var filter = 'pending';
  var detailOpen = false;
  var solutionQuery = '';
  var composing = false;
  var busy = false;
  var pendingReview = null;
  var titles = {solutions:'找回上次的解法',cards:'收件箱',skills:'技能审批',runs:'运行记录',coverage:'采集来源'};
  var runStates = {running:'运行中',succeeded:'已完成',failed:'失败',interrupted:'中断'};
  var runPhases = {sources:'读取来源',review:'处理审批',generation:'生成候选'};
  var approvalStages = {waiting:'等待审批决定', applying:'正在处理审批', recovered:'中断后已恢复'};
  var reviewHelp = {
    '两项均已勾选，须复核':'打开经验卡，只保留你要提交的一项，再同步。',
    '勾选格式有误':'打开经验卡，核对「采纳」和「跳过」各只有一项。',
    '原文已变，须复核':'原文和生成经验时的版本有变化。请打开原文，核对后再处理。',
    '审批决定冲突，须复核':'两种决定都已保留。请在智能体运行主机上确认采纳或跳过。',
    '已处理，收到冲突决定':'另一项决定在智能体处理后才同步到。请在运行主机上核对原结果。',
    '审批记录异常，须复核':'审批文件无法校验。请在智能体运行主机上核对审批记录。'
  };

  function node(tag, text, className) {
    var element = document.createElement(tag);
    if (text) element.textContent = text;
    if (className) element.className = className;
    return element;
  }
  function id(name) { return document.getElementById(name); }
  function clear(element) { while (element.firstChild) element.removeChild(element.firstChild); }
  function label(name, text) { id(name).textContent = text; }
  function status(text, error) { id('status').className = 'status' + (error ? ' error' : ''); label('status', text); }
  function needsReview(record) {
    return record.kind === 'card' && Object.prototype.hasOwnProperty.call(reviewHelp, record.review_issue || record.status);
  }
  function isPending(record) { return record.status === '待复核' || record.status === '待审批' || needsReview(record); }
  function isDone(record) { return record.status === '已入库' || record.status === '已启用'; }
  function currentEvidence(card) { return card.checked === true && !needsReview(card); }
  function dateLabel(date) { return new Date(date).toLocaleString(); }
  function button(text, className, action) {
    var item = node('button', text, className);
    item.type = 'button'; item.addEventListener('click', action); return item;
  }
  function api(method, path, body, callback) {
    var request = new XMLHttpRequest();
    request.open(method, path, true); request.timeout = 6500;
    if (body) request.setRequestHeader('Content-Type','application/json');
    request.onreadystatechange = function () {
      if (request.readyState !== 4 || request.status === 0) return;
      var answer;
      try { answer = JSON.parse(request.responseText); } catch (e) { answer = {error:'本机响应无法读取。'}; }
      callback(request.status, answer);
    };
    request.ontimeout = request.onerror = function () { callback(0, {error:'本机暂时无法连接，请刷新后确认。'}); };
    request.send(body ? JSON.stringify(body) : null);
  }
  function load(message) {
    api('GET','/api/state',null,function (code, result) {
      if (code !== 200) { status(result.error || '无法读取工作区。',true); return; }
      start(result); status(message || '');
    });
  }
  function start(result) {
    data = result;
    filter = data.cards.some(isPending) ? 'pending' : 'all';
    render();
  }
  function navigate(next) {
    id('records').scrollTop = 0;
    status('');
    if (view !== next) { view = next; selected = ''; detailOpen = false; }
    render();
  }
  function counts() {
    label('count-pending', data.cards.filter(isPending).length);
    label('count-saved', data.cards.filter(isDone).length);
    label('count-skills', data.skills.filter(isPending).length);
    var standalone = data.standalone === true;
    document.title = data.production === true || standalone ? '知行 · 个人智能体' : (data.demo ? '知行 · 体验样例' : '知行 · 真实试用');
    label('top-mode', data.offline ? '本机快照' : (data.demo ? '可交互 · 虚构样例' : '真实试用 · 只读'));
    label('rail-status', standalone ? '本地库' : (data.production === true ? '正式库' : (data.demo ? '独立样例' : '试用库')));
    var runs = data.runs || [];
    var latest = runs[runs.length - 1];
    var lamp = id('last-run').parentNode.parentNode.querySelector('.status-orb');
    lamp.className = 'status-orb' + (latest ? ' run-' + latest.status : '');
    label('last-run', latest ? (runStates[latest.status] || '状态未知') + '\n' + dateLabel(latest.finished || latest.started) :
      (data.slot ? '最近已处理周期\n' + data.slot : '暂无已处理周期'));
  }
  function visibleRows() {
    if (view === 'skills') return data.skills;
    if (view === 'solutions') return findAccepted(data.cards, solutionQuery);
    if (view !== 'cards') return [];
    if (filter === 'pending') return data.cards.filter(isPending);
    if (filter === 'saved') return data.cards.filter(isDone);
    return data.cards;
  }
  function findAccepted(cards, query) {
    var accepted = cards.filter(function (card) { return card.status === '已入库'; });
    function evidenceOrder(a,b) { return Number(currentEvidence(b)) - Number(currentEvidence(a)); }
    if (!query) return accepted.filter(currentEvidence).concat(accepted.filter(function (card) { return !currentEvidence(card); }));
    var parts = query.match(/[a-z0-9]+|[\u3400-\u9fff]+/g) || [];
    var terms = Object.create(null);
    parts.forEach(function (part) {
      if (!/[\u3400-\u9fff]/.test(part) || part.length === 1) terms[part] = true;
      else for (var offset = 1; offset < part.length; offset += 1) terms[part.slice(offset-1,offset+1)] = true;
    });
    var words = Object.keys(terms);
    if (!words.length) return [];
    return accepted.map(function (card, index) {
      var fields = [card.title, card.method, card.condition, card.evidence, card.section].map(normalizeSearch);
      var phrase = fields.indexOf(query) !== -1 || fields[0].indexOf(query) !== -1;
      var weights = [4, 3, 2, 1, 1];
      var hits = 0;
      var score = words.reduce(function (sum, word) {
        for (var field = 0; field < fields.length; field += 1) {
          if (fields[field].indexOf(word) < 0) continue;
          hits += 1;
          return sum + weights[field];
        }
        return sum;
      }, 0);
      return {card:card, index:index, hits:hits, score:score + (phrase ? 8 : 0)};
    }).filter(function (entry) {
      return entry.hits >= Math.max(1, Math.ceil(words.length / 3));
    }).sort(function (a,b) { return evidenceOrder(a.card,b.card) || b.score - a.score || a.index - b.index; })
      .map(function (entry) { return entry.card; });
  }
  function normalizeSearch(text) { return (text || '').normalize('NFKC').toLowerCase().trim(); }
  function moveSelection(offset) {
    var rows = visibleRows();
    var index = rows.map(function (item) { return item.id; }).indexOf(selected);
    var next = rows[index + offset];
    if (!next) return;
    selected = next.id; render();
    if (detailOpen) id('detail').focus();
    else id('records').querySelector('.chosen').focus();
  }
  function render() {
    var tabs = id('tabs').querySelectorAll('button');
    for (var i = 0; i < tabs.length; i += 1) {
      var active = tabs[i].getAttribute('data-tab') === view;
      tabs[i].className = 'nav' + (active ? ' current' : '');
      if (active) tabs[i].setAttribute('aria-current','page'); else tabs[i].removeAttribute('aria-current');
    }
    label('view-title',titles[view]);
    var searching = view === 'solutions';
    id('review-section').hidden = !searching && view !== 'cards' && view !== 'skills';
    id('run-section').hidden = view !== 'runs';
    id('coverage-section').hidden = view !== 'coverage';
    if (!data) return;
    counts();
    if (view === 'runs') { renderRuns(); return; }
    if (view === 'coverage') { renderCoverage(); return; }
    id('filter').hidden = view !== 'cards';
    id('solution-search').hidden = !searching;
    id('queue').setAttribute('aria-label', searching ? '解法结果' : '复核队列');
    var list = visibleRows();
    var filters = id('filter').querySelectorAll('button');
    for (var k = 0; k < filters.length; k += 1) {
      filters[k].setAttribute('aria-pressed', String(filters[k].getAttribute('data-filter') === filter));
    }
    var current = null;
    for (var j = 0; j < list.length; j += 1) if (list[j].id === selected) current = list[j];
    current = current || list[0]; selected = current ? current.id : '';
    id('review-grid').className = 'review-grid' + (searching ? ' searching' : '') + (detailOpen && current ? ' reading' : '');
    label('queue-count', list.length + ' 条');
    renderList(list); renderDetail(current);
  }
  function renderList(rows) {
    var list = id('records');
    var scroll = list.scrollTop;
    clear(list);
    if (!rows.length) {
      var empty = view === 'solutions' ? (solutionQuery ? '没有匹配的解法。' : '暂无已采纳的解法。') : '此处暂无记录。';
      list.appendChild(node('p',empty,'empty'));
      return;
    }
    rows.forEach(function (item) {
      var entry = button('', 'record' + (item.id === selected ? ' chosen' : ''), function () {
        selected = item.id; detailOpen = true; render(); id('detail').focus();
      });
      var dot = node('i','','record-dot' + (isPending(item) ? ' pending' : (isDone(item) ? ' done' : '')));
      dot.setAttribute('aria-hidden','true'); entry.appendChild(dot);
      entry.appendChild(node('span',item.title,'record-title'));
      var summary = needsReview(item) ? (item.review_issue || item.status) : (item.section || item.status);
      if (view === 'solutions' && !currentEvidence(item)) summary = '待核对 · ' + summary;
      entry.appendChild(node('span',summary,'record-meta'));
      entry.setAttribute('aria-pressed', item.id === selected ? 'true' : 'false');
      list.appendChild(entry);
    });
    list.scrollTop = scroll;
  }
  function clause(target, heading, text, className) {
    target.appendChild(node('dt',heading,className)); target.appendChild(node('dd',text || '原文未单列'));
  }
  function localNote(item, text, target, className) {
    return button(text,className,function () {
      parent.postMessage({type:'workbench-open',id:item.id,kind:item.kind,target:target},'*');
    });
  }
  function sourceControl(item, className) {
    if (data.offline) return localNote(item,'在 Obsidian 打开','source',className);
    if (!/^obsidian:\/\/open\?/.test(item.source_url || '')) return null;
    var link = node('a','在 Obsidian 打开',className);
    link.href = item.source_url;
    return link;
  }
  function renderSource(pane, item) {
    var area = node('section','','source-area');
    var top = node('div','','source-head');
    var identity = node('div');
    identity.appendChild(node('strong',item.source));
    var lines = item.context_line ? item.context_line+'、'+item.source_line : item.source_line;
    identity.appendChild(node('p',item.section+' · 第 '+lines+' 行'));
    top.appendChild(identity);
    var excerpt = node('div','','source'); excerpt.id = 'source-excerpt';
    var show = button('收起原文','quiet',function () {
      excerpt.hidden = !excerpt.hidden;
      show.textContent = excerpt.hidden ? '查看原文' : '收起原文';
      show.setAttribute('aria-expanded',String(!excerpt.hidden));
    });
    show.setAttribute('aria-expanded','true'); show.setAttribute('aria-controls',excerpt.id);
    top.appendChild(show); area.appendChild(top);
    var matches = ['condition','method','evidence'].map(function (field) {
      return {field:field,start:item.excerpt.indexOf(item[field]),text:item[field]};
    }).sort(function (first, second) { return first.start-second.start; });
    var offset = 0;
    matches.forEach(function (match) {
      if (match.start < offset || !match.text) return;
      excerpt.appendChild(document.createTextNode(item.excerpt.slice(offset,match.start)));
      excerpt.appendChild(node('mark',match.text,match.field)); offset = match.start+match.text.length;
    });
    excerpt.appendChild(document.createTextNode(item.excerpt.slice(offset))); area.appendChild(excerpt);
    var source = view !== 'solutions' && sourceControl(item,data.offline ? 'source-link quiet' : 'source-link');
    if (source) area.appendChild(source);
    if (!item.checked) area.appendChild(node('p','来源段落已变，请核对最新原文。','source-warning'));
    pane.appendChild(area);
  }
  function renderDetail(item) {
    var pane = id('detail'); clear(pane);
    if (!item) {
      if (view !== 'solutions') pane.appendChild(node('p',view === 'cards' && filter === 'pending' ? '没有待复核经验。' : '暂时没有可查看的记录。','empty'));
      return;
    }
    pane.appendChild(button('返回列表','back quiet',function () {
      detailOpen = false; render(); id('records').querySelector('.chosen').focus();
    }));
    var top = node('div','','detail-head');
    var needsSourceCheck = view === 'solutions' && !currentEvidence(item);
    top.appendChild(node('h3',item.title));
    top.appendChild(node('span',needsSourceCheck ? '已入库 · 待核对' : item.status,'badge'+(isDone(item) && !needsSourceCheck ? ' ok' : '')));
    pane.appendChild(top);
    if (item.kind === 'card') {
      var actions = node('div','','action-row');
      var mayReview = item.status === '待复核' && item.approval_stage !== 'applying' && !item.review_issue && item.checked &&
        (data.demo || data.localReview && item.decision_revision);
      if (!needsReview(item) && Object.prototype.hasOwnProperty.call(approvalStages, item.approval_stage)) {
        pane.appendChild(node('p',approvalStages[item.approval_stage],'detail-text'));
      }
      if (item.review_issue) pane.appendChild(node('strong',item.review_issue,'source-warning'));
      if (needsReview(item)) pane.appendChild(node('p',reviewHelp[item.review_issue || item.status],'detail-text'));
      if (item.review_issue) pane.appendChild(node('p','卡片编号 '+item.id,'detail-text review-card-id'));
      if (mayReview) {
        actions.appendChild(button(data.demo ? '采纳入库' : '采纳','primary',function(){confirm(pane,item,'采纳');}));
        actions.appendChild(button('跳过','quiet',function(){confirm(pane,item,'跳过');}));
      }
      if (view === 'solutions') {
        var openSource = sourceControl(item,'source-link primary');
        if (openSource) actions.appendChild(openSource);
      }
      if (data.demo) { pane.appendChild(actions); renderFeedback(pane,item,actions); }
      else if (data.offline) {
        actions.appendChild(localNote(item,'打开经验卡','review',mayReview || view === 'solutions' ? 'quiet' : 'primary'));
        pane.appendChild(actions);
      } else if (view === 'solutions') pane.appendChild(actions);
      else pane.appendChild(node('p','到 Obsidian 试用收件箱复核。'));
      var attributes = node('dl');
      clause(attributes,'适用条件',item.condition,'condition'); clause(attributes,'做法',item.method,'method');
      clause(attributes,'实测证据',item.evidence,'evidence');
      pane.appendChild(attributes);
      renderSource(pane,item);
    } else {
      pane.appendChild(node('p','启用后，下次生成经验卡会应用这条规则。','detail-text'));
      pane.appendChild(node('p',item.rule,'skill-rule'));
      pane.appendChild(node('p','当前技能版本为 '+(data.active || '初始版')+'。'));
      if (data.demo && isPending(item)) {
        var aa = node('div','','action-row');
        aa.appendChild(button('启用技能','primary',function(){confirm(pane,item,'启用技能');}));
        aa.appendChild(button('拒绝技能','quiet',function(){confirm(pane,item,'拒绝技能');})); pane.appendChild(aa);
      } else if (data.offline) {
        var review = node('div','','action-row');
        review.appendChild(localNote(item,'打开技能提案','review','quiet'));
        pane.appendChild(review);
      }
    }
  }
  function renderFeedback(pane, item, actions) {
    var editor = node('div','','feedback'); editor.hidden = true;
    var toggle = button('提出修正','quiet',function(){editor.hidden=!editor.hidden; if (!editor.hidden) input.focus();});
    var formLabel = node('label','下一次应该怎么做？'); formLabel.htmlFor='feedback-text';
    var input = node('textarea'); input.id='feedback-text'; input.maxLength=180;
    editor.appendChild(formLabel); editor.appendChild(input);
    editor.appendChild(button('提交技能提案','quiet',function(){
      var text=input.value.trim(); if (!text) {status('请先填写一条规则。',true);input.focus();return;} decide(item,'修正：'+text);
    }));
    actions.appendChild(toggle); pane.appendChild(editor);
  }
  function confirm(pane,item,decision) {
    var old=pane.querySelector('.confirmation');if (old) pane.removeChild(old);
    var box=node('div','','confirmation');
    var impact={采纳:'在本试用库新增一篇待验证的 TIL。',跳过:'这条候选会标为已跳过。',启用技能:'把此规则加入下一轮的提炼方法。',拒绝技能:'这条规则将保留为已拒绝的记录。'};
    box.appendChild(node('h4','确认'+decision));
    var instructions = data.standalone ? '决定保存在本机。运行 cycle 后更新 TIL 看板。' : '决定先保存到本机，智能体收到同步后处理。';
    box.appendChild(node('p',data.offline ? instructions : impact[decision]));
    var accept=button('确认'+decision,'primary',function(){decide(item,decision);});
    box.appendChild(accept);
    box.appendChild(button('取消','quiet',function(){pane.removeChild(box);pane.focus();}));
    var actions = pane.querySelector('.action-row');
    pane.insertBefore(box,actions ? actions.nextSibling : null);accept.focus();
  }
  function decide(item, decision) {
    if (busy) return;
    busy=true;status('正在记录本次决定。');
    if (data.offline) {
      pendingReview = {item:item,decision:decision,timer:setTimeout(function () {
        pendingReview=null; busy=false; status('未能确认保存结果，请打开经验卡核对。',true);
      },7000)};
      parent.postMessage({type:'workbench-review',id:item.id,decision:decision,revision:item.decision_revision},'*');
      return;
    }
    api('POST','/api/decision',{kind:item.kind,id:item.id,revision:item.revision,decision:decision},function(code,result){
      busy=false;
      if (code!==200) {status(result.error||'未能确认写入结果。',true);return;}
      var collection=item.kind==='card'?result.cards:result.skills;
      var next=collection.filter(function(row){return row.id===item.id;})[0];
      applyDecision(item,next,result);
      status(decision.indexOf('修正：')===0?'提案已交给技能审批。':(next ? '已回读结果：'+next.status+'。':'已记录。'));
    });
  }
  function applyDecision(item,next,result) {
    var oldIndex = visibleRows().map(function (row) { return row.id; }).indexOf(item.id);
    data=result;
    if (view === 'cards' && filter === 'pending' && item.id === selected && next && !isPending(next)) {
      var remaining = visibleRows();
      var following = remaining[oldIndex] || remaining[oldIndex-1];
      selected = following ? following.id : '';
      if (!following) detailOpen = false;
    }
    render();
    if (detailOpen && selected) id('detail').focus();
    else if (!selected) id('view-title').focus();
  }
  window.addEventListener('message',function (event) {
    var reply = event.data;
    var request = pendingReview;
    if (event.source !== parent || !request || !reply || reply.type !== 'workbench-review-result' ||
        reply.id !== request.item.id || reply.revision !== request.item.decision_revision || reply.decision !== request.decision) return;
    clearTimeout(request.timer); pendingReview=null; busy=false;
    if (!reply.ok) { status('快照或卡片已变化，请核对原卡后重试。',true); return; }
    var next = Object.assign({},request.item,{status:'待智能体处理'});
    var cards = data.cards.map(function (row) { return row.id === next.id ? next : row; });
    applyDecision(request.item,next,Object.assign({},data,{cards:cards}));
    status(data.standalone ? '已保存到本机。请运行 cycle 更新 TIL 看板。' : '已保存到本机，等待智能体处理。');
  });
  function renderRuns() {
    var list=id('run-list');clear(list);
    var last=node('div','','run-row');last.appendChild(node('strong',data.standalone ? '最近提炼周期' : '定时处理周期')); last.appendChild(node('p',data.slot||'暂无已记录周期'));list.appendChild(last);
    var runtime=node('div','','run-row');runtime.appendChild(node('strong',data.runtime));
    if (data.until) runtime.appendChild(node('p','本轮试用至 '+data.until.replace('T',' ').slice(0,16)));
    else if (data.demo) runtime.appendChild(node('p','练习决定记录在该样例工作区。'));
    list.appendChild(runtime);
    if (data.offline) {
      var saved = node('div','','run-row'); saved.appendChild(node('strong','快照生成时间'));
      saved.appendChild(node('p',dateLabel(data.published))); list.appendChild(saved);
    }
    (data.runs || []).slice().reverse().forEach(function(run){
      var row=node('div','','run-row');
      var heading=node('strong',runStates[run.status] || '状态未知','run-' + run.status);
      row.appendChild(heading);
      var counts=typeof run.candidates === 'number' && typeof run.accepted === 'number' ?
        '生成 '+run.candidates+' 条 · 采纳 '+run.accepted+' 条' : '计数未完成';
      row.appendChild(node('p',dateLabel(run.started)+' · '+(runPhases[run.phase] || '阶段未知')+' · '+counts));
      list.appendChild(row);
    });
    data.events.slice().reverse().forEach(function(event){
      var row=node('div','','run-row');row.appendChild(node('strong',event.decision));row.appendChild(node('p',event.title+' · '+event.date.replace('T',' ').slice(0,19)));list.appendChild(row);
    });
  }

  var receiptStateLabels = {completed:'采集任务已完成',failed:'采集任务失败',unavailable:'本轮回执未生成',
    review:'有输入需检查',deferred:'输入仍在写入',no_input:'未收到输入',written:'已写入归档',unchanged:'已核对，无新增'};

  function appendActivity(row, activities, index) {
    if (!Array.isArray(activities) || !activities.length) {
      row.appendChild(node('p','暂无采集回执'));
      return;
    }
    var issues = activities.filter(function (entry) { return entry.status === 'review' || entry.status === 'failed'; }).length;
    var missing = activities.filter(function (entry) { return entry.status === 'no_input'; }).length;
    var details = node('div','','coverage-receipts');
    var label = '采集回执 · ' + activities.length + ' 个入口';
    if (issues) { label += ' · ' + issues + ' 个待检查'; }
    if (missing) { label += ' · ' + missing + ' 个未收到输入'; }
    var entries = node('ul','','receipt-entries');
    entries.id = 'coverage-entries-' + index;
    entries.hidden = true;
    var toggle = button(label,'receipt-toggle',function () {
      entries.hidden = !entries.hidden;
      toggle.setAttribute('aria-expanded',entries.hidden ? 'false' : 'true');
    });
    toggle.setAttribute('aria-expanded','false');
    toggle.setAttribute('aria-controls',entries.id);
    details.appendChild(toggle);
    activities.forEach(function (entry) {
      var item = node('li','');
      var status = receiptStateLabels[entry.status] || '状态未知';
      if (typeof entry.written === 'number' && entry.written > 0) { status += ' · 写入 ' + entry.written + ' 项'; }
      item.appendChild(node('strong',entry.label + ' · ' + status));
      if (entry.checked) { item.appendChild(node('p','最近检查 ' + dateLabel(entry.checked))); }
      if (entry.latest) {
        var prefix = entry.latest_kind === 'archive' ? '最近写入归档 ' : '最近成功执行 ';
        item.appendChild(node('p',prefix + dateLabel(entry.latest)));
      }
      entries.appendChild(item);
    });
    details.appendChild(entries);
    row.appendChild(details);
  }

  function renderCoverage() {
    var list = id('coverage-list');
    clear(list);
    if (data.offline && !data.standalone) {
      list.appendChild(button('查看采集回执','quiet',function () {
        parent.postMessage({type:'workbench-open-capture-status'},'*');
      }));
    }
    var rows = data.coverage || [];
    if (!rows.length) {
      list.appendChild(node('p',data.coverage_state === 'missing' ? '等待采集汇总同步。' : '当前快照暂无采集来源数据。','empty'));
      return;
    }
    if (data.coverage_checked) {
      var stale = data.coverage_state === 'stale' || Date.now() - Date.parse(data.coverage_checked) > 2 * 60 * 60 * 1000;
      var summary = node('div','','run-row');
      summary.appendChild(node('strong',stale ? '沿用上次汇总' : '最近核对'));
      var timestamp = node('time',dateLabel(data.coverage_checked));
      timestamp.setAttribute('datetime',data.coverage_checked);
      var label = node('p','');
      label.appendChild(timestamp);
      summary.appendChild(label);
      list.appendChild(summary);
    }
    rows.forEach(function (item,index) {
      var row = node('div','','run-row coverage-row');
      row.appendChild(node('strong',item.name));
      row.appendChild(node('span',item.count === null ? '清单不可读' : item.count + ' 条已入库','badge'));
      row.appendChild(node('p',item.mode + (item.latest ? ' · 档案最近更新 ' + item.latest : '')));
      appendActivity(row,item.activity,index);
      list.appendChild(row);
    });
  }

  id('tabs').addEventListener('click',function (event) {
    var target = event.target;
    while (target !== this && !target.getAttribute('data-tab')) target = target.parentNode;
    if (target !== this) navigate(target.getAttribute('data-tab'));
  });
  id('filter').addEventListener('click',function (event) {
    var target = event.target;
    while (target !== this && !target.getAttribute('data-filter')) target = target.parentNode;
    if (target === this) return;
    id('records').scrollTop = 0;
    filter = target.getAttribute('data-filter');
    detailOpen = false;
    render();
  });
  var queryInput = id('solution-query');
  function updateQuery() {
    if (composing || !data) return;
    var next = normalizeSearch(queryInput.value.slice(0,120));
    if (next === solutionQuery) return;
    solutionQuery = next;
    selected = '';
    detailOpen = false;
    id('records').scrollTop = 0;
    render();
  }
  queryInput.addEventListener('input',updateQuery);
  queryInput.addEventListener('compositionstart',function () { composing = true; });
  queryInput.addEventListener('compositionend',function () { composing = false; updateQuery(); });
  queryInput.addEventListener('keydown',function (event) {
    if (event.keyCode !== 13 || composing) return;
    var first = id('records').querySelector('.chosen');
    if (first) first.click();
  });
  document.addEventListener('keydown',function (event) {
    if (!data || view === 'runs' || view === 'coverage' || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    var confirmation = id('detail').querySelector('.confirmation');
    if (event.keyCode === 27 && confirmation) {
      confirmation.parentNode.removeChild(confirmation);
      id('detail').focus();
      return;
    }
    var target = event.target;
    if (/^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName) || target.isContentEditable) return;
    if (event.keyCode === 27 && detailOpen) {
      var back = id('detail').querySelector('.back');
      if (back) back.click();
    }
    if (confirmation || busy) return;
    var arrow = id('records').contains(target) || target === id('detail');
    if (event.keyCode === 74 || (arrow && event.keyCode === 40)) { event.preventDefault(); moveSelection(1); }
    if (event.keyCode === 75 || (arrow && event.keyCode === 38)) { event.preventDefault(); moveSelection(-1); }
  });
  var offline = id('offline-data');
  if (offline) { start(JSON.parse(offline.textContent)); status(''); return; }
  var key=/^#key=([a-zA-Z0-9_-]{43})$/.exec(location.hash);
  if (key) {
    api('POST','/api/session',{token:key[1]},function(code,result){
      if (code!==200) {status(result.error || '无法打开工作区。',true);return;}
      history.replaceState(null,'',location.pathname);load();
    });
  } else load();
}());

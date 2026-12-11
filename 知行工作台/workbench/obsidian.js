'use strict';
var api = require('obsidian');
var template = WORKBENCH_TEMPLATE;
var viewType = 'personal-agent-workbench';
var currentFile = '_同步/个人智能体快照.json';
var previousFile = '_同步/个人智能体快照.上一版.json';
var inboxFolder = '_同步/经验收件箱/';
var approvalFolder = '_同步/审批记录';
var approvalText = '# 知行审批记录 v1\n';
var approvalCodes = {'采纳':'accept','跳过':'skip'};
var sources = WORKBENCH_SOURCES;
var recordId = /^[0-9a-f]{64}$/;

function readMarks(text) {
  var rows = text.replace(/\r\n/g, '\n').match(/^- \[[ xX]\] (采纳|跳过)[ \t]*$/gm) || [];
  var accepted = rows.filter(function (row) { return row.slice(6).trim() === '采纳'; });
  var skipped = rows.filter(function (row) { return row.slice(6).trim() === '跳过'; });
  if (accepted.length !== 1 || skipped.length !== 1) return null;
  var selected = rows.filter(function (row) { return row.charAt(3).toLowerCase() === 'x'; });
  return selected.length > 1 ? null : (selected.length ? selected[0].slice(6).trim() : '');
}

function reviewHash(text) {
  var bytes = new TextEncoder().encode('待复核\0' + text.replace(/\r\n/g, '\n'));
  return window.crypto.subtle.digest('SHA-256', bytes).then(function (buffer) {
    return Array.prototype.map.call(new Uint8Array(buffer), function (byte) {
      return ('0' + byte.toString(16)).slice(-2);
    }).join('');
  });
}

function decisionPath(id, revision, decision) {
  return approvalFolder + '/' + id + '-' + revision + '-' + approvalCodes[decision] + '.md';
}

function validSnapshot(snapshot, vault) {
  if (!snapshot || snapshot.schema !== 1 || snapshot.vault !== vault || typeof snapshot.published !== 'string' ||
      !Number.isFinite(Date.parse(snapshot.published))) return false;
  var data = snapshot.data;
  if (!data || data.offline !== true || data.demo !== false || !Array.isArray(data.cards) || !Array.isArray(data.skills) ||
      (data.production !== undefined && typeof data.production !== 'boolean') ||
      !['slot','active','until','runtime'].every(function (field) { return typeof data[field] === 'string'; })) return false;
  if (data.runs !== undefined && (!Array.isArray(data.runs) || !data.runs.every(function (row) {
    return row && ['status','phase','started','finished','slot'].every(function (field) { return typeof row[field] === 'string'; }) &&
      ['candidates','accepted'].every(function (field) { return row[field] === null || Number.isInteger(row[field]) && row[field] >= 0; });
  }))) return false;
  if (data.coverage !== undefined && (!Array.isArray(data.coverage) || data.coverage.length > 12 ||
      !data.coverage.every(function (row) {
        return row && typeof row.name === 'string' && typeof row.mode === 'string' &&
          (row.count === null || Number.isInteger(row.count) && row.count >= 0) &&
          typeof row.latest === 'string' && (row.latest === '' || /^\d{4}-\d{2}-\d{2}$/.test(row.latest)) &&
          (row.activity === undefined || Array.isArray(row.activity) && row.activity.length <= 6 &&
           row.activity.every(function (entry) {
             return entry && typeof entry.label === 'string' && entry.label.length <= 32 &&
               ['completed','failed','unavailable','review','deferred','no_input','written','unchanged'].indexOf(entry.status) >= 0 &&
               ['archive','execution'].indexOf(entry.latest_kind) >= 0 &&
               ['checked','latest'].every(function (field) {
                 return typeof entry[field] === 'string' && (!entry[field] || Number.isFinite(Date.parse(entry[field])));
               }) && (entry.written === null || Number.isInteger(entry.written) && entry.written >= 0 && entry.written <= 1000000);
           }));
      }))) return false;
  if (data.coverage_state !== undefined && ['fresh','stale','missing'].indexOf(data.coverage_state) < 0) return false;
  if (data.coverage_checked !== undefined && (typeof data.coverage_checked !== 'string' ||
      !Number.isFinite(Date.parse(data.coverage_checked)))) return false;
  function validRows(rows, kind, fields) {
    return rows.every(function (row) {
      return row && typeof row.id === 'string' && recordId.test(row.id) && row.kind === kind &&
        fields.every(function (field) { return typeof row[field] === 'string'; });
    });
  }
  return validRows(data.cards, 'card', ['title','status','source','section','condition','method','evidence','excerpt']) &&
    validRows(data.skills, 'skill', ['title','status','rule']);
}

class WorkbenchView extends api.ItemView {
  getViewType() { return viewType; }
  getDisplayText() { return '知行 · 个人智能体'; }
  getIcon() { return 'orbit'; }

  onOpen() {
    var self = this;
    this.contentEl.empty();
    this.contentEl.style.padding = '0';
    this.status = this.contentEl.createEl('p', {text:'正在读取本机快照…'});
    this.status.setAttribute('role', 'status');
    this.frame = this.contentEl.createEl('iframe');
    this.frame.title = this.getDisplayText();
    this.frame.setAttribute('sandbox', 'allow-scripts');
    this.frame.style.cssText = 'display:none;width:100%;height:100%;border:0';
    this.version = null;
    this.closed = false;
    this.registerDomEvent(window, 'message', function (event) { self.receive(event); });
    this.registerEvent(this.app.vault.on('modify', function (file) {
      if (file.path === currentFile) self.refresh();
    }));
    this.registerInterval(window.setInterval(function () { if (!document.hidden) self.refresh(); }, 15000));
    this.registerDomEvent(document, 'visibilitychange', function () { if (!document.hidden) self.refresh(); });
    return this.refresh();
  }
  onClose() { this.closed = true; return Promise.resolve(); }

  readSnapshot(path) {
    var adapter = this.app.vault.adapter;
    var vault = this.app.vault.getName();
    return adapter.stat(path).then(function (stat) {
      if (!stat || stat.type !== 'file' || stat.size > 2097152) throw Error('快照不可读');
      return adapter.read(path);
    }).then(function (raw) {
      var snapshot = JSON.parse(raw);
      if (!validSnapshot(snapshot, vault)) throw Error('快照校验失败');
      return snapshot;
    });
  }

  refresh() {
    if (this.reading || this.closed) return Promise.resolve();
    this.reading = true;
    var self = this;
    return this.readSnapshot(currentFile).then(function (snapshot) {
      if (self.closed) return;
      if (self.version && snapshot.published < self.version.published) throw Error('本机最近版本更新');
      return self.showSnapshot(snapshot, false).then(function () { self.status.hidden = true; });
    }).catch(function () {
      if (self.closed) return;
      var fallback = self.version ? self.showSnapshot(self.version, true) : self.readSnapshot(previousFile).then(function (snapshot) {
        if (!self.closed) return self.showSnapshot(snapshot, true);
      }, function () { /* Wait for synchronization. */ });
      return fallback.then(function () {
        if (self.closed) return;
        self.status.hidden = false;
        self.status.textContent = self.version ? '当前快照不可用，正在显示上次可用版本。' : '等待 Remotely Save 下载快照。';
      });
    }).then(function () { self.reading = false; });
  }

  candidate(id) {
    return this.app.vault.getAbstractFileByPath(inboxFolder + '经验-' + id.slice(0,12) + '.md');
  }

  localDecisions(id, revision) {
    var vault = this.app.vault;
    return Promise.all(Object.keys(approvalCodes).map(function (decision) {
      var file = vault.getAbstractFileByPath(decisionPath(id, revision, decision));
      if (!file) return false;
      if (!(file instanceof api.TFile) || file.stat.size > 64) throw Error('审批记录无效');
      return vault.read(file).then(function (text) {
        if (text !== approvalText) throw Error('审批记录无效');
        return true;
      });
    }));
  }

  showSnapshot(snapshot, fallback) {
    if (this.version && snapshot.published === this.version.published && this.fallback === fallback) return Promise.resolve();
    var self = this;
    var data = Object.assign({}, snapshot.data, {published:snapshot.published, events:[],
      localReview:!fallback && !!(window.crypto && window.crypto.subtle && window.TextEncoder)});
    return Promise.all(data.cards.map(function (row) {
      if (row.status !== '待复核' || typeof row.decision_revision !== 'string' || !recordId.test(row.decision_revision)) return row;
      var file = self.candidate(row.id);
      if (!(file instanceof api.TFile) || file.stat.size > 131072) return row;
      return Promise.resolve().then(function () {
        return self.localDecisions(row.id,row.decision_revision);
      }).then(function (decisions) {
        if (decisions[0] && decisions[1]) {
          return Object.assign({},row,{review_issue:'审批决定冲突，须复核'});
        }
        return self.app.vault.cachedRead(file).then(function (text) {
          return decisions[0] || decisions[1] || readMarks(text) ? Object.assign({},row,{status:'待智能体处理'}) : row;
        });
      }).catch(function () { return Object.assign({},row,{review_issue:'审批记录异常，须复核'}); });
    })).then(function (cards) {
      if (self.closed) return;
      data.cards = cards;
      self.frame.srcdoc = template.replace('WORKBENCH_DATA', function () {
        return JSON.stringify(data).replace(/</g, '\\u003c');
      });
      self.version = snapshot;
      self.fallback = fallback;
      self.frame.style.display = 'block';
    });
  }

  receive(event) {
    if (event.source !== this.frame.contentWindow || event.origin !== 'null' || !event.data || !this.version) return;
    var request = event.data;
    if (request.type === 'workbench-open-capture-status') {
      var path = '_同步/采集状态.md';
      if (!(this.app.vault.getAbstractFileByPath(path) instanceof api.TFile)) {
        new api.Notice('采集回执还没有同步到本机。'); return;
      }
      this.app.workspace.openLinkText(path, '', 'tab').catch(function () { new api.Notice('无法打开采集回执。'); });
      return;
    }
    if (typeof request.id !== 'string' || !recordId.test(request.id)) return;
    if (request.type === 'workbench-review') {
      var reply = {type:'workbench-review-result',id:request.id,revision:request.revision,decision:request.decision};
      this.review(request).then(function () { reply.ok = true; },function () { reply.ok = false; }).then(function () {
        event.source.postMessage(reply,'*');
      });
      return;
    }
    this.openNote(request);
  }

  review(request) {
    var self = this;
    var vault = this.app.vault;
    var version = this.version.published;
    if (this.fallback || typeof request.decision !== 'string' || !Object.prototype.hasOwnProperty.call(approvalCodes, request.decision) ||
        typeof request.revision !== 'string' || !recordId.test(request.revision)) return Promise.reject(Error('决定无效'));
    return this.readSnapshot(currentFile).then(function (current) {
      var row = current.data.cards.filter(function (item) { return item.id === request.id; })[0];
      if (self.closed || current.published !== version || !row || row.status !== '待复核' ||
          !row.checked || row.review_issue || row.decision_revision !== request.revision) throw Error('快照已变化');
      var file = self.candidate(row.id);
      if (!(file instanceof api.TFile) || file.stat.size > 131072) throw Error('卡片不可读');
      return vault.read(file).then(function (original) {
        if (readMarks(original) !== '') throw Error('已有决定或卡片格式异常');
        return reviewHash(original).then(function (digest) {
          if (digest !== request.revision) throw Error('卡片已变化');
          var folder = vault.getAbstractFileByPath(approvalFolder);
          var ready = folder ? Promise.resolve(folder) : vault.createFolder(approvalFolder);
          return ready.then(function (directory) {
            if (!(directory instanceof api.TFolder)) throw Error('审批目录不可用');
            return Promise.all([vault.read(file),self.localDecisions(row.id,request.revision)]);
          }).then(function (current) {
            if (current[0] !== original || current[1].some(Boolean) || self.closed) throw Error('卡片已变化');
            return vault.create(decisionPath(row.id,request.revision,request.decision),approvalText);
          });
        });
      });
    });
  }

  openNote(request) {
    if (request.type !== 'workbench-open' || typeof request.id !== 'string' || !recordId.test(request.id) ||
        (request.kind !== 'card' && request.kind !== 'skill')) return;
    var records = request.kind === 'card' ? this.version.data.cards : this.version.data.skills;
    var row = records.filter(function (item) { return item.id === request.id; })[0];
    if (!row) return;
    var path, heading = '';
    if (request.target === 'source' && row.kind === 'card' && sources.indexOf(row.source) !== -1 &&
        row.section.length <= 120 && !/[#\\\x00-\x1f]/.test(row.section)) {
      path = '笔记/' + row.source;
      heading = '#' + row.section;
    } else if (request.target === 'review') {
      path = inboxFolder + (row.kind === 'card' ? '经验-' : '技能-') + row.id.slice(0,12) + '.md';
    } else return;
    if (!(this.app.vault.getAbstractFileByPath(path) instanceof api.TFile)) {
      new api.Notice('这篇笔记还没有同步到本机。'); return;
    }
    this.app.workspace.openLinkText(path + heading, '', 'tab').catch(function () { new api.Notice('无法打开这篇笔记。'); });
  }
}

module.exports = class WorkbenchPlugin extends api.Plugin {
  onload() {
    var workspace = this.app.workspace;
    this.registerView(viewType, function (leaf) { return new WorkbenchView(leaf); });
    function show() {
      var leaf = workspace.getLeavesOfType(viewType)[0];
      if (leaf) return workspace.revealLeaf(leaf);
      leaf = workspace.getLeaf('tab');
      return leaf.setViewState({type:viewType, active:true}).then(function () { return workspace.revealLeaf(leaf); });
    }
    this.addCommand({id:'open', name:'打开个人智能体', callback:show});
    this.addRibbonIcon('orbit', '打开个人智能体', show);
  }
};

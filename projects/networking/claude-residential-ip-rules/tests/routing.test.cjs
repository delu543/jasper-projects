const {test} = require('node:test');
const assert = require('node:assert/strict');
const {build} = require('../src/routing.js');
const options = require('../examples/settings.example.json');
const microsoftDomains = ['live.com','live.net','microsoft.com','microsoftonline.com',
  'msauth.net','msftauth.net','msauthimages.net','outlook.com','hotmail.com',
  'office.com','office.net','arkoselabs.com','funcaptcha.com'];

test('Microsoft account routes and DNS follow each users selected fixed node', () => {
  for (const address of ['192.0.2.42', '198.51.100.73']) {
    const {c,o}=fixture();
    o.fixedNode={...c.proxies[0],name:'user-selected',server:address};
    o.residential={name:o.fixedNode.name,type:o.fixedNode.type,server:address,port:o.fixedNode.port};
    o.proxiedResolvers=['https://1.1.1.1/dns-query'];
    // A pre-existing user extension must not duplicate a newly built-in rule.
    o.extraClaudeDomains=['live.com','custom.example'];
    const r=build(c,o), rules=r.rules;
    assert.equal(r.proxies.find(p=>p.name==='住宅固定节点').server,address);
    assert.deepEqual(r['proxy-groups'][0].proxies,['住宅固定节点']);
    for (const domain of microsoftDomains) {
      const rule=`DOMAIN-SUFFIX,${domain},Claude 固定出口`;
      assert.equal(rules.filter(x=>x===rule).length,1);
      assert.ok(rules.indexOf(rule)>rules.indexOf('DOMAIN-SUFFIX,claudeusercontent.com,Claude 固定出口'));
      assert.ok(rules.indexOf(rule)<rules.indexOf('GEOSITE,PRIVATE,DIRECT'));
      assert.deepEqual(r.dns['nameserver-policy']['+.'+domain],['https://1.1.1.1/dns-query#Claude 固定出口']);
    }
  }
});

test('Microsoft policy increment preserves every unrelated generated setting', () => {
  const fs=require('node:fs'), vm=require('node:vm');
  const policy=require('../src/policy.json');
  const source=fs.readFileSync(require.resolve('../src/routing.js'),'utf8');
  const {c,o}=fixture();
  o.extraClaudeDomains=['custom.example'];
  o.proxiedResolvers=['https://9.9.9.9/dns-query'];
  const previousPolicy={...policy,claudeDomains:policy.claudeDomains.filter(d=>!microsoftDomains.includes(d))};
  const previous=JSON.parse(JSON.stringify(vm.runInNewContext(source+'\nbuild(input,options)',
    {ROUTING_POLICY:previousPolicy,input:c,options:o})));
  const next=build(c,o);
  // Retain the repository's existing per-protected-domain UDP rejection behavior.
  const additions=new Set(microsoftDomains.flatMap(d=>[
    `DOMAIN-SUFFIX,${d},Claude 固定出口`, `AND,((NETWORK,udp),(DOMAIN-SUFFIX,${d})),REJECT`]));
  assert.equal(next.rules.length-previous.rules.length,26);
  next.rules=next.rules.filter(r=>!additions.has(r));
  for (const domain of microsoftDomains) {
    assert.deepEqual(next.dns['nameserver-policy']['+.'+domain],['https://9.9.9.9/dns-query#Claude 固定出口']);
    delete next.dns['nameserver-policy']['+.'+domain];
  }
  assert.deepEqual(next,previous);
});
test('rendered Verge policy works without require or filesystem access', () => {
  const fs = require('node:fs'), vm = require('node:vm');
  const policy = fs.readFileSync(require.resolve('../src/policy.json'),'utf8');
  const source = fs.readFileSync(require.resolve('../src/routing.js'),'utf8');
  const {c,o}=fixture(); const context={input:c,options:o};
  vm.createContext(context);
  vm.runInContext('const ROUTING_POLICY = '+policy+';\n'+source+'\nresult=build(input,options)',context);
  assert.deepEqual(JSON.parse(JSON.stringify(context.result)),build(c,o));
});
function fixture() {
  const o = structuredClone(options);
  o.port=19080;o.residential={name:'fixture-node',server:'192.0.2.10',port:443,type:'vless'};
  o.claudePaths = ['/Applications/Claude.app/', '/Users/test/.local/share/claude/versions/'];
  o.codexPaths = ['/Applications/Codex.app/'];
  return {o, c: {proxies: [{...o.residential, uuid: 'fixture-only'}],
    tun: {enable: false}, dns: {'fake-ip-filter': ['*.local']},
    listeners: [{name: 'unrelated', type: 'http', port: 18080, listen: '127.0.0.1'}]}};
}
test('ordinary group references only ordinary provider, with US before other regions', () => {
  const {c,o}=fixture(); const r=build(c,o); const groups=r['proxy-groups'];
  assert.deepEqual(groups[2].proxies, ['REJECT','普通·美国','普通·其他地区']);
  for (const g of groups.slice(3)) {assert.deepEqual(g.use,['ordinary-only']); assert.deepEqual(g.proxies,['REJECT']);}
  assert.equal(groups[3].filter, groups[4]['exclude-filter']);
  for(const g of groups.slice(2)) assert.ok(!JSON.stringify(g).includes('住宅'));
});
test('residential selector has exactly one destination; listener pins same node', () => {
  const {c,o}=fixture(), r=build(c,o);
  for(const g of r['proxy-groups'].slice(0,1)) {assert.equal(g.type,'select');assert.deepEqual(g.proxies,['住宅固定节点']);}
  assert.equal(r.listeners.at(-1).proxy,'住宅固定节点');
  assert.equal(r.listeners.at(-1).listen,'127.0.0.1');
});
test('missing, renamed, duplicate or moved residential entrance becomes reject', () => {
  for(const change of [c=>c.proxies=[], c=>c.proxies[0].server='192.0.2.99',
    c=>c.proxies[0].name='renamed', c=>c.proxies.push({...c.proxies[0]})]) {
    const {c,o}=fixture(); change(c);
    assert.equal(build(c,o).proxies.find(p=>p.name==='住宅固定节点').type,'reject');
  }
});
test('rules prioritize Claude and Codex process before generic ChatGPT', () => {
  const {c,o}=fixture(),r=build(c,o),rules=r.rules;
  assert.ok(rules[0].endsWith(',REJECT'));
  const codex=rules.findIndex(x=>x.includes('Codex'));
  assert.ok(codex<rules.findIndex(x=>x==='DOMAIN-SUFFIX,chatgpt.com,ChatGPT 普通出口'));
  assert.equal(rules.at(-1),'MATCH,普通外网（美国优先）');
  assert.ok(rules.includes('GEOSITE,CN,DIRECT'));
  assert.ok(rules.includes('DOMAIN-SUFFIX,claudeusercontent.com,Claude 固定出口'));
});
test('preserves TUN, other listener and fake IP exclusions; deterministic/idempotent', () => {
  const {c,o}=fixture(), original=structuredClone(c), r=build(c,o);
  assert.deepEqual(c,original); assert.deepEqual(r.tun,c.tun);
  assert.deepEqual(r.dns['fake-ip-filter'],['*.local']);
  assert.deepEqual(r.listeners[0],c.listeners[0]); assert.deepEqual(build(r,o),r);
});
test('independent node DNS; residential domain DNS routed explicitly', () => {
  const {c,o}=fixture(),r=build(c,o);
  assert.deepEqual(r.dns['proxy-server-nameserver'],o.proxyServerNameservers);
  assert.deepEqual(r.dns['nameserver-policy']['+.claude.ai'],['https://1.1.1.1/dns-query#Claude 固定出口','https://8.8.8.8/dns-query#Claude 固定出口']);
});
test('port collision and unreviewed chain do not silently override', () => {
  const {c,o}=fixture(); c.listeners[0].port=o.port; assert.throws(()=>build(c,o),/conflicts/);
  c.listeners=[];c.proxies[0]['dialer-proxy']='another';assert.throws(()=>build(c,o),/Chained/);
});

test('only Claude uses residential by default; ChatGPT opt-in remains explicit', () => {
  const {c,o}=fixture(); const r=build(c,o);
  assert.deepEqual(r['proxy-groups'][1].proxies,['普通外网（美国优先）']);
  assert.deepEqual(r.dns['nameserver-policy']['+.openai.com'],['https://1.1.1.1/dns-query#普通外网（美国优先）','https://8.8.8.8/dns-query#普通外网（美国优先）']);
  o.chatgptResidential=true;const legacy=build(c,o);
  assert.deepEqual(legacy['proxy-groups'][1].proxies,['住宅固定节点']);
  assert.ok(legacy.rules.includes('DOMAIN-SUFFIX,chatgpt.com,ChatGPT 住宅出口'));
});
test('enabled TUN captures UDP and TCP DNS and retains unrelated options', () => {
  const {c,o}=fixture();c.tun={enable:true,stack:'gvisor','dns-hijack':['any:53']};
  const r=build(c,o);assert.deepEqual(r.tun['dns-hijack'],['any:53','tcp://any:53']);
  assert.equal(r.tun.stack,'gvisor');assert.deepEqual(build(r,o),r);
});
test('Windows paths escape backslashes, exact exe boundaries and case insensitive matches',()=>{
  const {c,o}=fixture();o.platform='win32';o.claudePaths=['C:\\Users\\测试\\Claude\\Claude.exe'];o.codexPaths=['C:\\Apps\\Codex\\Codex.exe'];
  const r=build(c,o), processRule=r.rules.find(x=>x.includes('PROCESS-PATH-REGEX'));
  assert.ok(processRule.includes('(?i)'));assert.ok(processRule.includes('Claude\\.exe$'));
  assert.ok(!r.rules.join('\n').includes('PROCESS-NAME,node.exe'));
});
test('embedded Code updates retain TCP pinning and UDP rejection without broadening other apps', () => {
  const {c,o}=fixture();
  const root='/Users/example.+/Library/Application Support/Claude/claude-code/';
  o.claudePaths.push(root);
  const rules=build(c,o).rules;
  const udpPrefix='AND,((NETWORK,udp),(PROCESS-PATH-REGEX,';
  const udp=rules.find(r=>r.startsWith(udpPrefix));
  const tcpPrefix='AND,((PROCESS-PATH-REGEX,';
  const tcp=rules.find(r=>r.startsWith(tcpPrefix));
  const pattern=udp.slice(udpPrefix.length,-')),REJECT'.length);
  assert.equal(tcp.slice(tcpPrefix.length).split('),(NOT,')[0],pattern);
  assert.ok(tcp.endsWith(',Claude 固定出口'));
  const matches=new RegExp(pattern);
  for(const version of ['version-one','version-two']) assert.ok(matches.test(root+version+'/claude'));
  for(const path of [root.slice(0,-1)+'-other/claude', root.replace('example.+','exampleXX')+'v/claude',
    '/Applications/Codex.app/Contents/MacOS/Codex','/usr/local/bin/node','/usr/bin/python3']) {
    assert.ok(!matches.test(path),path);
  }
});
test('Windows scripts never force TUN on; strict DNS is separate opt-in',()=>{
  const {c,o}=fixture();o.platform='win32';assert.equal(build(c,o).tun.enable,false);
  o.windowsTun=true;assert.equal(build(c,o).tun.enable,false);
  c.tun.enable=true;o.windowsDnsProtection=true;const r=build(c,o);assert.equal(r.tun.enable,true);assert.equal(r.tun['strict-route'],true);
  assert.equal(r.tun['auto-route'],true);assert.equal(r.dns['enhanced-mode'],'fake-ip');
  assert.deepEqual(r.tun['dns-hijack'],['any:53','tcp://any:53']);assert.deepEqual(build(r,o),r);
});
test('domain-only scope never generates an empty catch-all process regex',()=>{
  const {c,o}=fixture();o.claudePaths=[];o.codexPaths=[];
  const r=build(c,o);assert.ok(!r.rules.some(x=>x.includes('PROCESS-PATH-REGEX')));
  assert.ok(r.rules.includes('DOMAIN-SUFFIX,claude.ai,Claude 固定出口'));
});
test('personal regions and resolver choices replace US/CN assumptions',()=>{
  const {c,o}=fixture();o.preferredPattern='Japan|JP';o.directCountries=['JP'];o.directGeosites=[];o.directDomains=['internal.example'];o.directResolvers=['9.9.9.9'];o.proxiedResolvers=['https://dns.example/dns-query'];
  const r=build(c,o);assert.equal(r['proxy-groups'][3].filter,'Japan|JP');
  assert.ok(r.rules.includes('GEOIP,JP,DIRECT,no-resolve'));assert.ok(!r.rules.some(x=>x.includes('GEOIP,CN')||x.includes('GEOSITE,CN')));
  assert.deepEqual(r.dns['nameserver-policy']['+.claude.ai'],['https://dns.example/dns-query#Claude 固定出口']);
  assert.deepEqual(r.dns['direct-nameserver'],['9.9.9.9#DIRECT']);
});
test('universal snapshots decouple fixed route from active subscription and strip stale providers',()=>{
  const {c,o}=fixture();o.fixedNode={...c.proxies[0]};o.ordinaryProviders={a:{type:'inline',payload:[{name:'US ordinary',type:'http',server:'192.0.2.5',port:443}]},b:{type:'inline',payload:[{name:'JP ordinary',type:'http',server:'192.0.2.6',port:443}]}};
  c.proxies=[];c['proxy-providers']={old:{type:'http',url:'https://unused.invalid/'}};
  const r=build(c,o);assert.equal(r.proxies.length,1);assert.equal(r.proxies[0].server,o.fixedNode.server);
  assert.deepEqual(Object.keys(r['proxy-providers']),['a','b']);assert.deepEqual(r['proxy-groups'][3].use,['a','b']);
  assert.deepEqual(build(r,o),r);
});
test('known Claude domain UDP denied even with domain-only scope; unrelated listeners remain guarded',()=>{
  const {c,o}=fixture();o.claudePaths=[];o.codexPaths=[];
  assert.ok(build(c,o).rules.includes('AND,((NETWORK,udp),(DOMAIN-SUFFIX,claude.ai)),REJECT'));
  o.fixedNode=c.proxies[0];o.ordinaryProviders={};c.listeners[0].proxy='old-policy';
  assert.throws(()=>build(c,o),/depends on/);
});

test('optional public STUN protection precedes general routes and preserves private destinations', () => {
  const {c,o}=fixture();
  const before=build(c,o).rules;
  const after=build(c,{...o,publicStunGuard:true}).rules;
  assert.deepEqual(after.slice(1),before);
  for (const term of ['DOMAIN-KEYWORD,stun','DST-PORT,19302-19309','NOT,((GEOSITE,PRIVATE))','NOT,((GEOIP,private,no-resolve))']) {
    assert.ok(after[0].includes(term));
  }
});

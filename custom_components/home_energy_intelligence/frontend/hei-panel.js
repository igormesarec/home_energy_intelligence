const TABS = [
  ["overview", "mdi:home-outline", "Overview"],
  ["thermal", "mdi:home-thermometer-outline", "House Thermal Profile"],
  ["cop", "mdi:chart-bar", "COP & Efficiency"],
  ["history", "mdi:clock-outline", "History"],
  ["forecasts", "mdi:chart-timeline-variant", "Forecasts"],
  ["settings", "mdi:cog-outline", "Settings"],
];

const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (char) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
}[char]));
const n = (value, digits = 1) => value == null ? "—" : Number(value).toFixed(digits);
const addNullable = (...values) => values.some((value) => value == null)
  ? null : values.reduce((total, value) => total + Number(value), 0);
const exclusionSummary = (items=[]) => {
  const counts={}; for(const item of items){const reason=item.reason||"ambiguous evidence";counts[reason]=(counts[reason]||0)+1;}
  return `${items.length} source-days${items.length?`: ${Object.entries(counts).map(([reason,count])=>`${reason} ${count}`).join(", ")}`:""}`;
};
const recoveryCoverage = (items=[]) => items.length ? [...new Map(items.map(item=>[item.source_entity_id||item.source_key,item])).values()].slice(0,6).map(item=>{
  const coverage=item.expected_seconds>0&&!item.coverage_unknown_days&&item.coverage_seconds!=null?`${n(100*item.coverage_seconds/item.expected_seconds,1)}%`:"unavailable";
  return `${item.source_entity_id||item.source_key||"source unavailable"}: ${item.days??"?"} source-days, ${coverage} coverage`;
}).join("; ") : "source coverage unavailable";

class HomeEnergyIntelligencePanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this.active = "overview";
    this.loading = true;
    this.latest = null;
    this.history = [];
    this.historySummary = null;
    this.historyCoverage = null;
    this.settings = null;
    this.equipment = [];
    this.temperatureSources = [];
    this.overviewData = null;
    this.historyPreset = "today";
    this.historyStart = null;
    this.historyEnd = null;
    this.historyOlderMonth = null;
    this.selectedPeriod = null;
    this.historyOffset = 0;
    this.historyTotal = 0;
    this.responseProfileData = null;
    this.temperatureDiagnostics = null;
    this.historicalEnergyPreview = null;
    this.historicalPreviewStatus = null;
    this.historicalEvidenceOnly = false;
    this.electricityRecoveryJob = null;
    this.electricityRecoveryTimer = null;
    this.temperatureRecoveryAttest = false;
    this.temperatureRecoveryStart = null;
    this.temperatureRecoveryEnd = null;
    this.temperatureRepairResult = null;
    this.temperatureBackfillJob = null;
    this.temperatureBackfillPolling = null;
    this.temperatureTimelineData = null;
    this.temperatureTimelineError = null;
    this.v02Report = null;
    this.thermalLedger = null;
    this.thermalEdit = null;
    this.monthlyReport = null;
    this.selectedMonthReport = null;
    this.analysisMode="month";this.analysisPeriod=null;this.analysisData=null;
    this.analysisLower=0;this.analysisUpper=5;
    this.analysisMetrics=["vendor_combined_cop","provisional_shelly_combined_cop"];
    this.selectedYearReport = null;
    this.monthlyLedger = null;
    this.monthlyEdit = null;
    this.ftcEdit = null; this.ftcNotice = null; this.ftcError = null;
    this.monthlyEndMonth = null;
    this.monthlyMetricIds = null;
    this.temperatureChartSequence = 0;
    this.heatingIntensity=false;this.heatingTrendVisible=true;this.monthlyProfileNormalized=false;
    this.profileOutdoorRows=[];
    this.copReportMode="seasonal";this.copReportSource="vendor";this.copSimpleData=null;this.copAdvancedOpen=false;
  }

  set hass(value) {
    const first = !this._hass;
    this._hass = value;
    if (first) {
      this.load();
      this._poll = window.setInterval(() => this.load(false), 5 * 60 * 1000);
      try {const id=Number(window.sessionStorage?.getItem("hei_temperature_backfill_job"));if(id>0){this.temperatureBackfillJob={job_id:id};this.pollTemperatureBackfill();}} catch (_) { /* Storage can be disabled by the browser. */ }
    }
  }
  set panel(value) { this._panel = value; }
  disconnectedCallback() { if (this._poll) window.clearInterval(this._poll); if(this.temperatureBackfillPolling)window.clearTimeout(this.temperatureBackfillPolling); }

  async load(showLoading = true) {
    if (showLoading) this.loading = true;
    this.error = null;
    this.render();
    try {
      const overview = await this._hass.callWS({ type: "home_energy_intelligence/overview" });
      this.overviewData = overview;
      this.monthlyEndMonth ||= String(overview.cutoff_local || overview.latest?.local_date || "").slice(0,7) || null;
      const history = await this._hass.callWS(this.historyRequest());
      let settings = null;
      try {
        settings = await this._hass.callWS({ type: "home_energy_intelligence/settings" });
      } catch (error) {
        if (!String(error?.code || error?.message || error).includes("unauthorized")) throw error;
      }
      this.latest = overview.latest;
      this.equipment = (overview.equipment || []).filter((item) => item.enabled);
      this.temperatureSources = (overview.temperature_sources || []).filter((item) => item.enabled);
      this.history = history.records || [];
      this.siteRecoveryStatus = history.site_recovery_status;
      this.historyTotal = history.total || 0;
      this.historySummary = history.summary;
      this.historyCoverage = history.period_coverage;
      this.responseProfileData = history.response_profile;
      this.selectedPeriod = history.selected_period;
      this.settings = settings;
      try { if(!this.reconstructionBytes)this.siteReconstruction=await this._hass.callWS({type:"home_energy_intelligence/site_reconstruction_load"}); }
      catch(error) { this.reconstructionError=`Saved estimate unavailable: ${error?.message||String(error)}`; }
      await this.loadTemperatureTimeline(history, overview, false);
      try { await this.loadV02(history, false); }
      catch (error) { this.v02Report=null; this.refreshError=`Optional thermal report: ${error?.message || String(error)}`; }
      if(!this.monthlyReport&&this.monthlyEndMonth){
        try { this.monthlyReport=await this._hass.callWS({type:"home_energy_intelligence/monthly_report",end_month:this.monthlyEndMonth,count:13});this.monthlyMetricIds||=[...(this.monthlyReport.default_metric_ids||[])]; }
        catch(error) { this.refreshError=`Monthly evidence: ${error?.message || String(error)}`; }
      }
    } catch (error) {
      if (this.overviewData) {
        this.refreshError = error?.message || String(error);
        this.overviewData.stale = true;
      } else this.error = error?.message || String(error);
    }
    this.loading = false;
    this.render();
  }

  async loadV02(historyResponse = null, shouldRender = true) {
    const period = historyResponse?.selected_period || this.selectedPeriod;
    if (!period?.start_date || !period?.end_date) return;
    this.v02Report = await this._hass.callWS({type:"home_energy_intelligence/v02_report",start_date:period.start_date,end_date:period.end_date});
    try { this.thermalLedger = await this._hass.callWS({type:"home_energy_intelligence/thermal_readings"}); }
    catch(error) { if(!String(error?.code||error?.message||error).includes("unauthorized")) throw error; this.thermalLedger=null; }
    await this.loadMonthly(false);
    this.selectedYearReport=null;
    if(["this_year","previous_year","current_season","previous_season"].includes(this.historyPreset)){
      this.selectedYearReport=await this._hass.callWS({type:"home_energy_intelligence/monthly_report",end_month:period.end_date.slice(0,7),count:12});
    }
    const selectedMonth=this.fullCalendarMonth(period);
    this.selectedMonthReport=null;
    if(selectedMonth){
      const existing=this.monthlyReport?.rows?.find((row)=>row.month===selectedMonth);
      this.selectedMonthReport=existing||((await this._hass.callWS({type:"home_energy_intelligence/monthly_report",end_month:selectedMonth,count:1})).rows||[])[0]||null;
    }
    this.copOutdoorRows=[];
    const source=this.representativeSource("outdoor"),copRows=this.selectedYearReport?.rows||(selectedMonth&&this.selectedMonthReport?[this.selectedMonthReport]:[]);
    if(source&&copRows.length){try{
      const timeline=await this._hass.callWS({type:"home_energy_intelligence/temperature_timeline",start_date:period.start_date,end_date:period.end_date,resolution:"daily",source_ids:[source.source_id]});
      const groups=new Map();for(const interval of timeline.intervals||[]){const key=String(interval.local_date||"").slice(0,7),item=interval.temperatures?.[source.source_id];if(!item)continue;const g=groups.get(key)||{key,valid:0,expected:0,weighted:0,dates:new Set()};g.dates.add(interval.local_date);g.expected+=Number(item.expected_seconds)||0;if(item.mean!=null&&item.valid_seconds>0){g.valid+=Number(item.valid_seconds);g.weighted+=Number(item.mean)*Number(item.valid_seconds);}groups.set(key,g);}
      this.copOutdoorRows=[...groups.values()].map(g=>{const [y,m]=g.key.split('-').map(Number),days=[31,(y%4===0&&(y%100!==0||y%400===0))?29:28,31,30,31,30,31,31,30,31,30,31][m-1];return {key:g.key,mean:g.valid?g.weighted/g.valid:null,coverage:g.expected?100*g.valid/g.expected:null,complete_dates:g.dates.size===days};});
    }catch(error){this.copOutdoorRows=[];}}
    if (shouldRender) this.render();
  }

  async loadMonthly(shouldRender = true) {
    if(!this.monthlyEndMonth)return;
    this.monthlyReport=await this._hass.callWS({type:"home_energy_intelligence/monthly_report",end_month:this.monthlyEndMonth,count:13});
    this.monthlyMetricIds ||= [...(this.monthlyReport.default_metric_ids||[])];
    await this.loadProfileOutdoor();
    try{this.monthlyLedger=await this._hass.callWS({type:"home_energy_intelligence/monthly_ecodan_snapshots",start_month:this.monthlyReport.months?.[0],end_month:this.monthlyReport.months?.at(-1)});}
    catch(error){if(!String(error?.code||error?.message||error).includes("unauthorized"))throw error;this.monthlyLedger=null;}
    if(shouldRender)this.render();
  }

  async loadProfileOutdoor() {
    this.profileOutdoorRows=[];
    const source=this.representativeSource("outdoor"),months=this.monthlyReport?.months||[];
    if(!source||!months.length)return;
    const last=months.at(-1),year=Number(last.slice(0,4)),month=Number(last.slice(5,7));
    const days=[31,(year%4===0&&(year%100!==0||year%400===0))?29:28,31,30,31,30,31,31,30,31,30,31][month-1];
    try {
      const data=await this._hass.callWS({type:"home_energy_intelligence/temperature_timeline",start_date:`${months[0]}-01`,end_date:`${last}-${days}`,resolution:"daily",source_ids:[source.source_id]});
      const grouped=new Map();
      for(const interval of data.intervals||[]){const key=interval.local_date.slice(0,7),item=interval.temperatures?.[source.source_id];if(!item)continue;const row=grouped.get(key)||{key,valid:0,expected:0,total:0};row.expected+=Number(item.expected_seconds)||0;if(item.mean!=null&&item.valid_seconds>0){row.valid+=Number(item.valid_seconds);row.total+=Number(item.mean)*Number(item.valid_seconds);}grouped.set(key,row);}
      this.profileOutdoorRows=[...grouped.values()].map((row)=>({key:row.key,mean:row.valid?row.total/row.valid:null,coverage:row.expected?100*row.valid/row.expected:null}));
    }catch(error){this.profileOutdoorRows=[];this.profileOutdoorError=error?.message||String(error);}
  }

  fullCalendarMonth(period) {
    const start=period?.start_date||"",end=period?.end_date||"";
    if(!/^\d{4}-\d{2}-01$/.test(start)||end.slice(0,7)!==start.slice(0,7))return null;
    const year=Number(start.slice(0,4)),month=Number(start.slice(5,7));
    if(month<1||month>12)return null;
    const days=[31,(year%4===0&&(year%100!==0||year%400===0))?29:28,31,30,31,30,31,31,30,31,30,31][month-1];
    return end===`${start.slice(0,7)}-${days}`?start.slice(0,7):null;
  }

  historyRequest() {
    return {type:"home_energy_intelligence/history", limit:90, offset:this.historyOffset,
      preset:this.historyPreset,
      ...(this.historyPreset === "today" && this.overviewData?.cutoff_utc
        ? {cutoff_utc:this.overviewData.cutoff_utc}:{}),
      ...(this.historyPreset === "custom" && this.historyStart ? {start_date:this.historyStart}:{}),
      ...(this.historyPreset === "custom" && this.historyEnd ? {end_date:this.historyEnd}:{}),
      ...(this.historyPreset === "older_month" && this.historyOlderMonth ? {older_month:this.historyOlderMonth}:{})};
  }

  temperatureForRole(record, role) {
    const source = this.representativeSource(role);
    return source ? record?.temperatures?.[source.source_id] : null;
  }

  representativeSource(role) {
    const configuredId = this.overviewData?.[`representative_${role}_source_id`];
    return configuredId
      ? this.temperatureSources.find((item) => item.source_id === configuredId) || null
      : null;
  }

  temperatureQualityLabel(summary) {
    if (!summary) return "Missing";
    const reasons = (summary.rejected_reasons || summary.rejections || [])
      .map((item) => typeof item === "string" ? item : item?.reason)
      .filter(Boolean).map((item) => String(item).replaceAll("_", " "));
    if (summary.quality === "filtered") return `Filtered samples${reasons.length ? `: ${[...new Set(reasons)].join(", ")}` : ""}`;
    if (summary.quality === "partial" && (summary.rejected_count || reasons.length)) return `Partial: filtered samples${reasons.length ? ` (${[...new Set(reasons)].join(", ")})` : ""}`;
    return String(summary.quality || "missing").replaceAll("_", " ");
  }

  async loadTemperatureTimeline(historyResponse = null, overview = null, shouldRender = true) {
    const period = historyResponse?.selected_period || this.selectedPeriod;
    const data = overview || this.overviewData;
    const sourceIds = [data?.representative_indoor_source_id, data?.representative_outdoor_source_id].filter(Boolean);
    if (!period?.start_date || !period?.end_date || !sourceIds.length) {
      this.temperatureTimelineData = null;
      this.temperatureTimelineError = null;
      if (shouldRender) this.render();
      return;
    }
    const resolution = period.start_date === period.end_date ? "hourly" : "daily";
    try {
      this.temperatureTimelineData = await this._hass.callWS({
        type: "home_energy_intelligence/temperature_timeline",
        start_date: period.start_date, end_date: period.end_date,
        resolution, source_ids: [...new Set(sourceIds)],
      });
      this.temperatureTimelineError = null;
    } catch (error) {
      this.temperatureTimelineData = null;
      this.temperatureTimelineError = error?.message || String(error);
    }
    if (shouldRender) this.render();
  }

  selectedRecord() { return this.historySummary || (this.historyPreset === "today" ? this.latest : null); }

  kpis() {
    const r = this.selectedRecord();
    if (!r) return [
      ["mdi:flash", "Whole-House Electricity", null, "blue"],
      ["mdi:radiator", "Heating Electricity", null, "red"],
      ["mdi:water", "DHW Electricity", null, "orange"],
      ["mdi:heat-wave", "Heating + DHW", null, "orange"],
      ["mdi:snowflake", "Cooling Electricity", null, "blue"],
      ["mdi:white-balance-sunny", "PV Generation", null, "amber"],
      ["mdi:leaf", "Self-Sufficiency", null, "green", "%"],
    ];
    const energy = r.energy || {};
    const heatingKnown = energy.known_operational_space_heating_kwh ?? energy.known_space_heating_kwh;
    const dhwKnown = energy.known_operational_dhw_kwh ?? energy.known_dhw_kwh;
    const heatingDhwKnown = Number.isFinite(heatingKnown) && Number.isFinite(dhwKnown) ? heatingKnown + dhwKnown : null;
    return [
      ["mdi:flash", "Whole-House Electricity", energy.household_kwh, "blue", "kWh", r.known_household_kwh],
      ["mdi:radiator", "Heating Electricity", energy.space_heating_kwh, "red", "kWh", heatingKnown],
      ["mdi:water", "DHW Electricity", energy.dhw_kwh, "orange", "kWh", dhwKnown],
      ["mdi:heat-wave", "Heating + DHW", energy.heating_and_dhw_kwh, "orange", "kWh", Number.isFinite(heatingDhwKnown) ? heatingDhwKnown : null],
      ["mdi:snowflake", "Cooling Electricity", energy.cooling_kwh, "blue", "kWh", energy.known_cooling_kwh],
      ["mdi:white-balance-sunny", "PV Generation", energy.pv_kwh, "amber", "kWh", r.known_pv_kwh],
      ["mdi:leaf", "Self-Sufficiency", energy.self_sufficiency_percent, "green", "%"],
    ];
  }

  tabs() {
    return `<nav class="tabs" aria-label="Home Energy Intelligence sections">${TABS.map(([id, icon, label]) => `
      <button class="tab ${this.active === id ? "active" : ""}" data-tab="${id}">
        <ha-icon icon="${icon}"></ha-icon><span>${label}</span>
      </button>`).join("")}</nav>`;
  }

  quality(record) {
    const value = record?.quality || "missing";
    const stored = record?.stored_quality;
    const title = record?.quality_basis
      ? `Derived from independent coverage layers${stored && stored !== value ? `; stored legacy label: ${stored}` : ""}`
      : "Persisted source quality";
    return `<span class="quality ${esc(value)}" title="${esc(title)}">${esc(value)}</span>`;
  }

  evidence(value, known) {
    if (value != null) return `${n(value)} kWh`;
    if (known != null) return `${n(known)} kWh <span class="quality partial">known subtotal</span>`;
    return `<span class="missing">Unavailable</span>`;
  }

  siteRecovery(record, field) {
    const key={pv_kwh:"pv",import_kwh:"import",export_kwh:"export"}[field];
    return key ? record?.provisional_site?.[key] : null;
  }

  siteRecoveryDetail(recovered) {
    const gaps=recovered?.missing_interval_details==="recorded"?`missing intervals: ${(recovered.missing_intervals_utc||[]).map(item=>`${item.start_utc}–${item.end_utc}`).join(", ")||"none"}`:"exact missing intervals not recorded";
    return `${recovered?.source_entity_id||"source unavailable"} · ${recovered?.mapping_status||"mapping unavailable"} · ${n(recovered?.coverage_seconds,0)}/${n(recovered?.expected_seconds,0)} seconds · ${gaps}`;
  }

  reconstructionView() {
    const data=this.siteReconstruction;
    if(!data)return "";
    const rows=data.rows.filter(row=>(!this.selectedPeriod?.start_date||row.local_date>=this.selectedPeriod.start_date)&&(!this.selectedPeriod?.end_date||row.local_date<=this.selectedPeriod.end_date));
    if(!rows.length)return "";
    const keys=["pv","import","export","household"],label={pv:"PV",import:"Grid import",export:"Grid export",household:"Indicative household"};
    const value=(row,key)=>key==="household"?row.household_indicative_kwh:row.sources[key].value_kwh;
    const totals=keys.map(key=>`${label[key]} ${n(rows.reduce((sum,row)=>sum+value(row,key),0),3)} kWh`).join(" · ");
    const width=Math.max(520,rows.length*32+50),step=(width-50)/rows.length,max=Math.max(1,...rows.flatMap(row=>keys.map(key=>value(row,key))));
    const bars=rows.map((row,i)=>keys.map((key,j)=>{const v=value(row,key),source=row.sources[key],detail=source?`${source.quality} · ${source.first_local}–${source.last_local} · boundary gaps ${n(source.start_gap_min,0)}/${n(source.end_gap_min,0)} min`:'sources are not aligned; indicative arithmetic';return `<rect x="${40+i*step+j*step/5}" y="${140-v/max*110}" width="${Math.max(1,step/5-1)}" height="${v/max*110}" fill="${['#e3a008','#238ee8','#8b5cf6','#7c8798'][j]}" opacity="0.5" stroke-dasharray="3 2"><title>${esc(row.local_date)} · ${esc(label[key])} ${n(v,3)} kWh · historical estimate · ${esc(detail)} · source identity not provided · non-additive</title></rect>`;}).join("")+((i===0||i===rows.length-1||i%7===0)?`<text x="${40+i*step}" y="158">${esc(row.local_date.slice(5))}</text>`:"")).join("");
    const table=rows.map(row=>`<tr><td>${esc(row.local_date)}</td>${keys.map(key=>`<td>${n(value(row,key),3)} kWh</td>`).join("")}<td>${keys.slice(0,3).map(key=>`${esc(label[key])}: ${esc(row.sources[key].quality)}; gaps ${n(row.sources[key].start_gap_min,0)}/${n(row.sources[key].end_gap_min,0)} min`).join(" · ")}</td></tr>`).join("");
    return `<article class="card page-card"><h2>Historical reconstruction estimates · ${esc(data.month)}</h2><p class="warning">Source entity IDs were not supplied in the CSV; mapping is unverified. These are non-additive historical estimates, separate from authoritative and recovered values. Household is indicative because meter intervals may not align. Counter endpoint timestamps cannot be independently verified. ${data.stored?`Saved estimate · imported ${esc(data.imported_at)} · SHA-256 ${esc(data.csv_sha256)}`:'Unsaved preview in this browser session.'}</p><p>Selected dates: ${rows.length} · ${esc(totals)}</p><p>${keys.map((key,i)=>`<span style="color:${['#e3a008','#238ee8','#8b5cf6','#7c8798'][i]}">● ${esc(label[key])}</span>`).join(' · ')}</p><div class="series-scroll"><svg viewBox="0 0 ${width} 170" style="width:${width}px;height:170px" role="img" aria-label="Historical estimated PV grid and indicative household electricity">${bars}</svg></div><div class="table-wrap"><table><thead><tr><th>Date</th>${keys.map(key=>`<th>${esc(label[key])} kWh</th>`).join("")}<th>Source quality and start/end gaps</th></tr></thead><tbody>${table}</tbody></table></div><button class="primary reconstruction-csv">Export historical estimates CSV</button></article>`;
  }

  exportReconstructionCsv() {
    const data=this.siteReconstruction;if(!data)return;
    const rows=data.rows.filter(row=>(!this.selectedPeriod?.start_date||row.local_date>=this.selectedPeriod.start_date)&&(!this.selectedPeriod?.end_date||row.local_date<=this.selectedPeriod.end_date));
    const fields=[["date","pv_kwh","import_kwh","export_kwh","household_indicative_kwh","evidence","source_mapping",...['pv','import','export'].flatMap(key=>[`${key}_quality`,`${key}_first_local`,`${key}_last_local`,`${key}_start_gap_min`,`${key}_end_gap_min`])],...rows.map(row=>[row.local_date,row.sources.pv.value_kwh,row.sources.import.value_kwh,row.sources.export.value_kwh,row.household_indicative_kwh,"historical estimate; non-additive; household indicative","unverified; source IDs not supplied",...['pv','import','export'].flatMap(key=>[row.sources[key].quality,row.sources[key].first_local,row.sources[key].last_local,row.sources[key].start_gap_min,row.sources[key].end_gap_min])])];
    const csv=fields.map(row=>row.map(value=>`"${String(value??"").replaceAll('"','""')}"`).join(",")).join("\r\n"),link=document.createElement("a");link.href=URL.createObjectURL(new Blob([csv],{type:"text/csv"}));link.download=`historical-site-estimates-${data.month}.csv`;link.click();URL.revokeObjectURL(link.href);
  }

  siteEvidence(record, field) {
    const value=record?.energy?.[field], recovered=this.siteRecovery(record,field);
    const detail=recovered?this.siteRecoveryDetail(recovered):"";
    if(value!=null)return `${n(value)} kWh${recovered?.status==="overlapping_reference"?` <small title="${esc(detail)}">Recovered reference ${n(recovered.value_kwh)} kWh, non-additive</small>`:""}`;
    if(recovered?.status==="provisional_partial")return `${n(recovered.value_kwh)} kWh <span class="quality partial" title="${esc(detail)}">provisional partial</span>`;
    if(recovered?.status==="overlapping_reference")return `<span class="missing">Unavailable</span> <small title="${esc(detail)}">Recovered reference ${n(recovered.value_kwh)} kWh, non-additive</small>`;
    return `<span class="missing">Unavailable${recovered?.reason?`: ${esc(recovered.reason)}`:""}</span>`;
  }

  splitQuality(record) {
    const labels=[];const energy=record?.energy||{};const devices=energy.equipment||[];
    if(record?.partial===true||record?.finalized===false)labels.push(["partial","incomplete period"]);
    if(record?.household_kwh==null)labels.push(["missing","missing meter"]);
    if(devices.some((row)=>row.available===false||row.classification_complete===false))labels.push(["partial","incomplete classification"]);
    if(devices.some((row)=>["uncertain","estimated","filtered"].includes(row.quality)||Number(row.assumed_heating_kwh||row.selected_heating_kwh||row.estimated_heating_kwh||row.selected_cooling_kwh||row.estimated_cooling_kwh||row.known_assumed_heating_kwh||row.known_selected_heating_kwh||row.known_estimated_heating_kwh||row.known_selected_cooling_kwh||row.known_estimated_cooling_kwh||0)>0))labels.push(["filtered","estimated allocation"]);
    const temperatureMissing=["indoor","outdoor"].some((role)=>{const source=this.representativeSource(role);return source&&record?.temperatures?.[source.source_id]?.mean==null;});
    if(temperatureMissing)labels.push(["temperature-missing","temperature evidence missing"]);
    if(!labels.length)labels.push(["good","complete"]);
    return labels.map(([css,label])=>`<b class="quality ${css}">${esc(label)}</b>`).join(" ");
  }

  splitChart() {
    const history = [...this.history].slice(0, 6).reverse();
    const records = history;
    if (!records.length) return `<div class="empty">No validated daily records yet.</div>`;
    const max = Math.max(1, ...records.map((r) => r.household_kwh ?? r.known_household_kwh ?? 0));
    const ticks=this.axisTicks(0,max);
    return `<div class="bar-chart-shell"><div class="bar-axis">${ticks.map((value)=>`<span style="bottom:${100*value/max}%">${n(value,1)} kWh</span>`).join("")}</div><div class="bars" role="img" aria-label="Daily electricity split with numeric kWh axis">${records.map((r) => {
      const total = r.household_kwh ?? r.known_household_kwh;
      const heat = r.energy?.space_heating_kwh ?? r.energy?.known_space_heating_kwh ?? null;
      const dhw = r.energy?.dhw_kwh ?? r.energy?.known_operational_dhw_kwh ?? r.energy?.known_dhw_kwh ?? null;
      const cool = r.energy?.cooling_kwh ?? r.energy?.known_cooling_kwh ?? null;
      const idle = r.energy?.idle_kwh ?? r.energy?.known_idle_kwh ?? null;
      const otherHvac = r.energy?.other_hvac_kwh ?? r.energy?.known_other_hvac_kwh ?? null;
      const other = r.energy?.other_household_kwh ?? null;
      const unknown = r.energy?.unknown_kwh ?? null;
      const discrepancy = r.energy?.unallocated_discrepancy_kwh;
      const scale = 150 / max;
      const segment=(name,value,css)=>Number.isFinite(value)&&value>0?`<i class="seg ${css}" style="height:${value*scale}px" title="${esc(name)}: ${n(value)} kWh · ${n(total>0?100*value/total:null)}% · ${esc(r.energy?.quality || r.quality)} · ${esc(r.local_date)}"></i>`:"";
      const unavailable=[["heating",heat],["DHW",dhw],["cooling",cool],["idle",idle],["other HVAC",otherHvac],["other household",other],["unclassified HVAC electricity",unknown]].filter(([,value])=>value==null).map(([name])=>name);
      return `<div class="bar-col" title="${esc(r.local_date)}">
        <div class="bar-plot"><div class="bar" style="height:${Math.max(2,(total||0)*scale)}px">${segment("Unclassified HVAC electricity",unknown,"unknown")}${segment("Other household",other,"other")}${segment("Other HVAC (fan/dry)",otherHvac,"other-hvac")}${segment("Idle/standby",idle,"idle")}${segment(r.energy?.cooling_kwh==null&&cool!=null?"Known partial cooling":"Cooling",cool,"cool")}${segment(r.energy?.dhw_kwh==null&&dhw!=null?"Known partial DHW":"DHW",dhw,"dhw")}${segment(r.energy?.space_heating_kwh==null&&heat!=null?"Known partial space heating":"Space heating",heat,"heat")}</div></div>
        <span>${esc(r.local_date.slice(5))}</span><details class="split-details"><summary>Quality</summary><div class="split-quality">${this.splitQuality(r)}</div>${unavailable.length?`<small title="Unavailable is not measured zero">Unavailable: ${unavailable.map(esc).join(", ")}</small>`:""}${discrepancy!=null&&Math.abs(discrepancy)>.05?`<b class="discrepancy">Δ ${n(discrepancy)} kWh</b>`:""}${other!=null&&other<0?`<b class="discrepancy">Other ${n(other)} kWh</b>`:""}</details></div>`;
    }).join("")}</div></div><div class="legend"><i class="dot heat"></i>Heating <i class="dot dhw"></i>DHW <i class="dot cool"></i>Cooling <i class="dot idle"></i>Idle <i class="dot other-hvac"></i>Other HVAC <i class="dot other"></i>Other household <i class="dot unknown"></i>Unclassified HVAC electricity <b class="discrepancy">Δ discrepancy (signed)</b></div>`;
  }

  scatterChart() {
    const evidence=this.responseProfileData?.points||[];
    const excluded=evidence.filter((point)=>point.status!=="validated");
    const area=Number(this.overviewData?.floor_area_m2);
    const points=evidence.filter((point)=>point.status==="validated"&&point.outdoor_mean_c!=null&&Number.isFinite(Number(point.outdoor_mean_c))&&point.heating_electricity_kwh!=null&&Number.isFinite(Number(point.heating_electricity_kwh))&&(!this.heatingIntensity||area>0)).map((point)=>[
      Number(point.outdoor_mean_c),Number(point.heating_electricity_kwh)/(this.heatingIntensity?area:1),point.local_date,
      point.outdoor_coverage_percent,point.equipment_heating||[],
    ]);
    const validNumber=(v)=>v!=null&&Number.isFinite(Number(v));
    const outdoorBlocked=new Set(["invalid_local_date","representative_outdoor_not_configured","representative_source_not_measured_outdoor_air","outdoor_temperature_unavailable","invalid_outdoor_temperature","outdoor_coverage_unknown","insufficient_outdoor_coverage","invalid_outdoor_quality"]);
    const dailyPartial=excluded.filter(p=>validNumber(p.outdoor_mean_c)&&validNumber(p.supported_heating_subtotal_kwh)&&Number(p.supported_heating_subtotal_kwh)>=0&&!(p.exclusion_reasons||[]).some(r=>outdoorBlocked.has(r))&&(!this.heatingIntensity||area>0)).map(p=>({local_date:p.local_date,outdoor_mean_c:p.outdoor_mean_c,outdoor_coverage_percent:p.outdoor_coverage_percent,known_heating_kwh:p.supported_heating_subtotal_kwh,value:Number(p.supported_heating_subtotal_kwh)/(this.heatingIntensity?area:1),components:(p.equipment_heating||[]).map(c=>({...c,heating_kwh:c.space_heating_kwh,source_entity_id:c.classification_source})),missing_sources:(p.exclusion_reasons||[]).map(reason=>({display_name:"Exclusion",reason}))}));
    const occupied=new Set([...points.map(p=>p[2]),...dailyPartial.map(p=>p.local_date)]);
    const recovered=(this.v02Report?.recovered_heating?.whole_house||[]).filter(p=>!occupied.has(p.local_date)&&validNumber(p.outdoor_mean_c)&&validNumber(p.known_heating_kwh)&&Number(p.known_heating_kwh)>=0&&(!this.heatingIntensity||area>0)).map(p=>({...p,value:Number(p.known_heating_kwh)/(this.heatingIntensity?area:1)}));
    const provisional=[...dailyPartial,...recovered];
    const unavailable=excluded.filter(p=>!provisional.some(q=>q.local_date===p.local_date));
    const legend=`<p class="muted">● Validated ${points.length} · ◯ Partial / provisional ${provisional.length} · Unavailable ${unavailable.length}. All excluded days remain in the evidence table; partial observations never enter the regression.</p>`;
    const plottedDetails=`<details><summary>Plotted daily observations (including overlapping points)</summary><div class="table-wrap"><table><thead><tr><th>Date</th><th>Evidence</th><th>Outdoor</th><th>Heating</th><th>Source / reason</th></tr></thead><tbody>${points.map(p=>`<tr><td>${esc(p[2])}</td><td>Validated</td><td>${n(p[0])} °C</td><td>${n(p[1],3)}</td><td>${esc(p[4].map(c=>c.display_name).join(", "))}</td></tr>`).join("")}${provisional.map(p=>`<tr><td>${esc(p.local_date)}</td><td>Partial / provisional</td><td>${n(p.outdoor_mean_c)} °C</td><td>${n(p.value,3)}</td><td>${esc(p.missing_sources.map(c=>c.reason).join(", ")||"provisional evidence")}</td></tr>`).join("")}</tbody></table></div></details>`;
    const diagnostics=excluded.length?`<details><summary>${excluded.length} excluded day(s) — qualification evidence</summary><div class="table-wrap"><table><thead><tr><th>Date</th><th>Outdoor</th><th>Coverage</th><th>Heating</th><th>Reason</th></tr></thead><tbody>${excluded.map((point)=>`<tr><td>${esc(point.local_date)}</td><td>${n(point.outdoor_mean_c)} °C</td><td>${point.outdoor_coverage_percent==null?"Unavailable":n(point.outdoor_coverage_percent,2)+"%"}</td><td>${n(point.heating_electricity_kwh)} kWh</td><td>${esc((point.exclusion_reasons||[]).join(", "))}</td></tr>`).join("")}</tbody></table></div></details>`:"";
    const controls=`<div class="monthly-controls"><label>Y-axis <select class="heating-axis"><option value="energy" ${!this.heatingIntensity?"selected":""}>kWh/day</option><option value="intensity" ${this.heatingIntensity?"selected":""}>kWh/m²/day</option></select></label><label><input class="heating-trend" type="checkbox" ${this.heatingTrendVisible?"checked":""}> Show Trendline</label><span>Configured area: ${area>0?n(area,0)+" m²":"Unavailable"}</span></div>`;
    if (!points.length&&!provisional.length) return `${controls}${legend}<div class="empty">No backend-qualified outdoor-temperature/heating points for this period.</div>${diagnostics}`;
    const xs = points.map((p) => p[0]); const ys = points.map((p) => p[1]);
    const plottedX=xs.concat(provisional.map(p=>Number(p.outdoor_mean_c))),plottedY=ys.concat(provisional.map(p=>p.value));
    const xmin = Math.min(...plottedX) - 1, xmax = Math.max(...plottedX) + 1;
    const ymax = Math.max(1, ...plottedY) * 1.1;
    const px = (x) => 42 + ((x - xmin) / Math.max(1, xmax - xmin)) * 480;
    const py = (y) => 180 - (y / ymax) * 145;
    const unit=this.heatingIntensity?"kWh/m²/day":"kWh/day";
    const numericAxes=this.axisTicks(0,ymax).map((value)=>`<text x="4" y="${py(value)+4}">${n(value,this.heatingIntensity?3:1)}</text>`).join("")+this.axisTicks(xmin,xmax).map((value)=>`<text x="${px(value)}" y="205" text-anchor="middle">${n(value,1)} °C</text>`).join("");
    const meanX=xs.reduce((a,b)=>a+b,0)/xs.length,meanY=ys.reduce((a,b)=>a+b,0)/ys.length,varianceX=xs.reduce((s,x)=>s+(x-meanX)**2,0),varianceY=ys.reduce((s,y)=>s+(y-meanY)**2,0);
    const slope=points.length>=3&&varianceX>0&&varianceY>0?xs.reduce((s,x,i)=>s+(x-meanX)*(ys[i]-meanY),0)/varianceX:null;
    const intercept=slope==null?null:meanY-slope*meanX,r2=slope==null?null:1-ys.reduce((s,y,i)=>s+(y-(intercept+slope*xs[i]))**2,0)/varianceY;
    const observedMin=xs.length?Math.min(...xs):null,observedMax=xs.length?Math.max(...xs):null,validated=slope!=null&&slope<0&&points.length>=10&&observedMax-observedMin>=8&&r2>=.5;
    const trend=slope==null?"Unavailable":`${validated?"Validated physical heating response":"Exploratory statistical fit, not a validated physical model"} · y = ${n(slope,4)}x ${intercept<0?"−":"+"} ${n(Math.abs(intercept),4)} ${unit} · slope ${n(slope,4)} ${unit}/°C · R² ${n(r2,3)} · ${points.length} qualified days · ${excluded.length} excluded days · observed ${n(observedMin)}–${n(observedMax)} °C`;
    return `${controls}${legend}<svg viewBox="0 0 550 215" class="chart" style="overflow:hidden" role="img" aria-label="Heating electricity versus outdoor temperature"><defs><clipPath id="heating-scatter-plot"><rect x="42" y="35" width="480" height="145"/></clipPath></defs>
      ${numericAxes}
      ${[0, .25, .5, .75, 1].map((v) => `<line x1="42" x2="522" y1="${35 + v * 145}" y2="${35 + v * 145}" />`).join("")}
      <g clip-path="url(#heating-scatter-plot)">${this.heatingTrendVisible&&slope!=null?`<line x1="${px(observedMin)}" y1="${py(intercept+slope*observedMin)}" x2="${px(observedMax)}" y2="${py(intercept+slope*observedMax)}" style="stroke:#ef4444;stroke-width:2;${validated?"":"stroke-dasharray:5 4"}"/>`:""}${points.map((p) => `<circle cx="${px(p[0])}" cy="${py(p[1])}" r="5" style="fill:#238ee8;stroke:#238ee8" tabindex="0"><title>${esc(p[2])}: ${n(p[0])} °C, ${n(p[1],3)} ${unit} · coverage ${n(p[3],2)}% · ${p[4].map((item)=>`${esc(item.display_name)} ${n(item.space_heating_kwh)} kWh (confirmed ${n(item.confirmed_heating_kwh)}, assumed/selected/estimated ${n(item.uncertain_heating_kwh)}; ${esc(item.classification_quality)})`).join(" · ")}</title></circle>`).join("")}${provisional.map(p=>`<circle cx="${px(Number(p.outdoor_mean_c))}" cy="${py(p.value)}" r="6" tabindex="0" style="fill:var(--card-background-color,#fff);stroke:#d97706;stroke-dasharray:2 2"><title>${esc(p.local_date)} · provisional partial known subtotal ${n(p.value,3)} ${unit} · outdoor ${n(p.outdoor_mean_c,2)} °C (${n(p.outdoor_coverage_percent,1)}%) · ${p.components.map(c=>`${esc(c.display_name)} ${n(c.heating_kwh,3)} kWh · ${esc(c.source_entity_id||"source unavailable")} · confirmed ${n(c.confirmed_heating_kwh,3)} / assumed, selected or estimated ${n(c.uncertain_heating_kwh,3)} kWh · coverage ${n(c.coverage_percent,1)}%`).join("; ")} · missing ${p.missing_sources.map(c=>`${esc(c.display_name)}: ${esc(c.reason)}`).join(", ")||"none recorded"}</title></circle>`).join("")}</g>
    </svg><p class="muted">${unit} · ${provisional.length} provisional partial subtotal(s), excluded from regression · Trendline: ${esc(trend)}</p>${plottedDetails}${diagnostics}`;
  }

  recoveredHeatingChart() {
    const evidence=this.v02Report?.recovered_heating||{points:[],excluded:[]},area=Number(this.overviewData?.floor_area_m2);
    const points=(evidence.points||[]).filter(p=>!this.heatingIntensity||area>0), excluded=evidence.excluded||[];
    const groups=new Map();
    for(const p of [...(evidence.points||[]).map(p=>({...p,source_key:`equipment.${p.equipment_id}`,diagnostic_reason:"eligible provisional"})),...excluded]){const month=String(p.local_date||"").slice(0,7),reason=p.diagnostic_reason||p.reason||"conflicting_evidence",key=JSON.stringify([month,p.source_key,reason]);const g=groups.get(key)||{month,source:p.source_key,reason,count:0,kwh:0,known:0,missing:0};g.count++;if(p.meter_kwh!=null&&Number.isFinite(Number(p.meter_kwh))){g.kwh+=Number(p.meter_kwh);g.known++;}else g.missing++;groups.set(key,g);}
    const summary=groups.size?`<details><summary>Recovery eligibility by month and equipment</summary><p>Counts cover recovered source-days only. Meter kWh are evidence, not heating; overlapping and pre-commissioning readings are non-additive. Missing kWh remain unavailable.</p><div class="table-wrap"><table><thead><tr><th>Month</th><th>Equipment</th><th>Outcome</th><th>Source-days</th><th>Known meter kWh</th></tr></thead><tbody>${[...groups.values()].map(g=>`<tr><td>${esc(g.month)}</td><td>${esc(g.source)}</td><td>${esc(g.reason)}</td><td>${g.count}</td><td>${g.known?n(g.kwh,3):"Unavailable"}${g.missing?` (${g.missing} unavailable)`:""}</td></tr>`).join("")}</tbody></table></div></details>`:"";
    const identities=(evidence.points||[]).length?`<details><summary>Eligible recovered source identities</summary><ul>${evidence.points.map(p=>`<li>${esc(p.local_date)} · ${esc(p.display_name)} · recovered entity ${esc(p.source_entity_id||"Unavailable")} · applicable mapping ${esc((p.mapping_entity_ids||[]).join(", ")||"Unavailable")}</li>`).join("")}</ul></details>`:"";
    const details=excluded.length?`<details><summary>${excluded.length} excluded source-day(s)</summary><p>Only the first failing eligibility gate is shown. An authoritative hourly record blocks the entire recovered source-day; its recorded window is not proof of the exact overlap.</p><ul>${excluded.map(p=>`<li>${esc(p.local_date)} · ${esc(p.source_key)} · ${esc(p.diagnostic_reason||p.reason||"conflicting_evidence")} · recovered entity ${esc(p.source_entity_id||"Unavailable")} · applicable mapping ${esc((p.mapping_entity_ids||[]).join(", ")||"Unavailable")} · meter ${n(p.meter_kwh,3)} kWh · outdoor coverage ${n(p.outdoor_coverage_percent,1)}%${p.blocked_source_day_seconds!=null?` · blocked source-day ${n(p.blocked_source_day_seconds/3600,1)} h; actual overlap unknown`:""}</li>`).join("")}</ul></details>`:"";
    if(!points.length)return `<p class="muted">No eligible recovered heating points. Historical source mappings and commissioning dates require explicit confirmation.</p>${summary}${details}`;
    const unit=this.heatingIntensity?"kWh/m²/day":"kWh/day",xs=points.map(p=>Number(p.outdoor_mean_c)),ys=points.map(p=>Number(p.heating_kwh)/(this.heatingIntensity?area:1));
    const xmin=Math.min(...xs)-1,xmax=Math.max(...xs)+1,ymax=Math.max(.001,...ys)*1.1,px=x=>45+(x-xmin)*450/(xmax-xmin),py=y=>175-y*140/ymax;
    return `<p class="muted">Provisional source-specific heating, ${points.length} points; never included in verified regression or whole-house totals. Unknown and DHW remain separate.</p><svg class="chart" viewBox="0 0 550 215" role="img" aria-label="Provisional recovered heating by outdoor temperature">${[0,.25,.5,.75,1].map(v=>`<g><line x1="45" x2="495" y1="${py(v*ymax)}" y2="${py(v*ymax)}"/><text x="3" y="${py(v*ymax)+4}">${n(v*ymax,2)}</text></g>`).join("")}${points.map((p,i)=>`<circle cx="${px(xs[i])}" cy="${py(ys[i])}" r="5" style="fill:var(--card-background-color,#fff);stroke:#d97706;stroke-dasharray:2 2"><title>${esc(p.local_date)} · ${esc(p.display_name)} · ${esc(p.source_entity_id)} · provisional ${n(ys[i],3)} ${unit} · ${n(p.outdoor_mean_c,2)} °C · outdoor coverage ${n(p.outdoor_coverage_percent,1)}% · meter ${n(p.meter_coverage_seconds,0)} / ${n(p.day_seconds,0)} seconds · ${esc(JSON.stringify(p.categories))}</title></circle>`).join("")}<text x="45" y="202">${n(xmin,1)} °C</text><text x="460" y="202">${n(xmax,1)} °C</text></svg>${summary}${identities}${details}`;
  }

  recoveryIntervalDiagnostics() {
    const rows=this.v02Report?.recovered_heating?.interval_diagnostics||[];
    if(!rows.length)return `<p class="muted">No unambiguous blocked equipment source-days in this period.</p>`;
    const groups=new Map();for(const r of rows){const g=groups.get(r.equipment_id)||{count:0,a:0,ak:0,r:0,rk:0,overlap:0,nonoverlap:0,unknown:0,unverified:0};g.count++;if(r.authoritative_kwh!=null){g.a+=r.authoritative_kwh;g.ak++;}if(r.recovered_kwh!=null){g.r+=r.recovered_kwh;g.rk++;}if(r.overlap_seconds==null)g.unverified++;else{g.overlap+=r.overlap_seconds;g.nonoverlap+=r.nonoverlap_seconds;}g.unknown+=r.unknown_seconds;groups.set(r.equipment_id,g);}
    const hours=v=>n(v/3600,2),energy=(v,k,total)=>k?`${n(v,3)}${k<total?` (${total-k} unavailable)`:""}`:"Unavailable";
    return `<details><summary>Read-only blocked source-day interval diagnostics (${rows.length})</summary><p>Meter values are non-additive references. Unknown overlap is never treated as zero; only independently located intervals are compared. No recovery or allocation is performed.</p><div class="table-wrap"><table><thead><tr><th>Equipment</th><th>Blocked days</th><th>Authoritative known kWh</th><th>Recovered known kWh</th><th>Proven overlap h</th><th>Supported non-overlap h</th><th>Unknown h</th></tr></thead><tbody>${[...groups].map(([id,g])=>`<tr><td>${esc(id)}</td><td>${g.count}</td><td>${energy(g.a,g.ak,g.count)}</td><td>${energy(g.r,g.rk,g.count)}</td><td>${g.unverified===g.count?"Unknown":hours(g.overlap)}${g.unverified&&g.unverified<g.count?` (${g.unverified} unknown)`:""}</td><td>${g.unverified===g.count?"Unknown":hours(g.nonoverlap)}</td><td>${hours(g.unknown)}</td></tr>`).join("")}</tbody></table></div><details><summary>Source-day details</summary><div class="table-wrap"><table><thead><tr><th>Date / equipment / entity</th><th>Local day h</th><th>Authoritative intervals</th><th>Recovered intervals</th><th>Overlap / non-overlap / unknown h</th></tr></thead><tbody>${rows.map(r=>`<tr><td>${esc(r.local_date)} · ${esc(r.equipment_id)} · ${esc(r.source_entity_id||"Unavailable")}</td><td>${hours(r.day_seconds)}</td><td>${r.authoritative_intervals.length?esc(JSON.stringify(r.authoritative_intervals)):"Unknown"}${r.authoritative_intervals_complete?"":" (incomplete)"}</td><td>${r.recovered_intervals?esc(JSON.stringify(r.recovered_intervals)):"Unknown"}</td><td>${r.overlap_seconds==null?"Unknown":hours(r.overlap_seconds)} / ${r.nonoverlap_seconds==null?"Unknown":hours(r.nonoverlap_seconds)} / ${hours(r.unknown_seconds)}</td></tr>`).join("")}</tbody></table></div></details></details>`;
  }

  responseProfile() {
    const area=Number(this.overviewData?.floor_area_m2); const source=this.representativeSource("outdoor");
    if(!source) return `<div class="empty">Configure a representative measured outdoor-air sensor to build the electrical response curve.</div>`;
    if(!(area>0)) return `<div class="empty">Configure floor area to normalize electrical space-heating demand.</div>`;
    const evidence=this.responseProfileData?.points||[];const excluded=evidence.filter((record)=>record.status!=="validated");
    const points=evidence.filter((record)=>record.status==="validated").map((record)=>({x:Number(record.outdoor_mean_c),y:Number(record.normalized_heating_kwh_m2_day),date:record.local_date,coverage:Number(record.outdoor_coverage_percent),hp:Number(record.heat_pump_heating_kwh||0),ac:Number(record.ac_heating_kwh||0),uncertain:Number(record.uncertain_heating_kwh||0)}));
    const diagnostics=excluded.length?`<details><summary>${excluded.length} excluded day(s) — evidence retained</summary><div class="table-wrap"><table><thead><tr><th>Date</th><th>Outdoor</th><th>Coverage</th><th>Heating</th><th>Reason</th></tr></thead><tbody>${excluded.map((row)=>`<tr><td>${esc(row.local_date)}</td><td>${n(row.outdoor_mean_c)} °C</td><td>${n(row.outdoor_coverage_percent,0)}%</td><td>${n(row.heating_electricity_kwh)} kWh</td><td>${esc((row.exclusion_reasons||[]).join(", "))}</td></tr>`).join("")}</tbody></table></div></details>`:"";
    if(!points.length)return `<div class="empty">Insufficient validated data. Daily exclusions remain available below.</div>${diagnostics}`;
    const bins=new Map();for(const point of points){const key=Math.floor(point.x/2)*2;const bucket=bins.get(key)||{x:0,y:0,hp:0,ac:0,n:0};bucket.x+=point.x;bucket.y+=point.y;bucket.hp+=point.hp;bucket.ac+=point.ac;bucket.n+=1;bins.set(key,bucket);}const series=[...bins.values()].map((bucket)=>({x:bucket.x/bucket.n,y:bucket.y/bucket.n,hp:bucket.hp/bucket.n,ac:bucket.ac/bucket.n,n:bucket.n})).sort((a,b)=>a.x-b.x);
    const xs=points.map((p)=>p.x),ys=points.map((p)=>p.y),xMean=xs.reduce((a,b)=>a+b,0)/xs.length,yMean=ys.reduce((a,b)=>a+b,0)/ys.length;const denominator=xs.reduce((sum,x)=>sum+(x-xMean)**2,0);const slope=denominator?xs.reduce((sum,x,index)=>sum+(x-xMean)*(ys[index]-yMean),0)/denominator:null;const intercept=slope==null?null:yMean-slope*xMean;const residual=slope==null?null:ys.reduce((sum,y,index)=>sum+(y-(intercept+slope*xs[index]))**2,0);const variance=ys.reduce((sum,y)=>sum+(y-yMean)**2,0);const r2=residual==null||variance===0?null:1-residual/variance;const degreeDays=points.reduce((sum,p)=>sum+Math.max(0,18-p.x),0);const outdoorSpan=Math.max(...xs)-Math.min(...xs);const minimumPoints=Number(this.responseProfileData?.minimum_regression_points||10),minimumSpan=Number(this.responseProfileData?.minimum_outdoor_span_c||8),minimumR2=Number(this.responseProfileData?.minimum_regression_r_squared||.5);const modelValid=points.length>=minimumPoints&&outdoorSpan>=minimumSpan&&r2!=null&&r2>=minimumR2;
    const maxY=Math.max(.01,...series.map((p)=>p.y))*1.1,minX=Math.min(...series.map((p)=>p.x))-1,maxX=Math.max(...series.map((p)=>p.x))+1,px=(x)=>44+(x-minX)/Math.max(1,maxX-minX)*470,py=(y)=>178-y/maxY*142;
    const annualReady=this.historyCoverage?.complete&&["this_year","previous_year","current_season","previous_season"].includes(this.historyPreset);const annual=this.historySummary?.energy?.space_heating_kwh;
    return `<div class="response-evidence"><p><b>Source:</b> ${esc(source.display_name)} · <b>floor area:</b> ${n(area,0)} m² · minimum outdoor coverage ${n(this.responseProfileData?.minimum_temperature_coverage_percent,0)}%</p><svg viewBox="0 0 550 215" class="chart" role="img" aria-label="Whole-house electrical space-heating response"><line x1="44" x2="514" y1="178" y2="178"/>${series.map((p)=>`<circle cx="${px(p.x)}" cy="${py(p.y)}" r="${Math.min(9,4+p.n)}"><title>${n(p.x)} °C · ${n(p.y,3)} kWh/m²/day · HP ${n(p.hp)} kWh/day · AC ${n(p.ac)} kWh/day · ${p.n} day(s)</title></circle>`).join("")}${this.axisTicks(0,maxY).map((value)=>`<text x="8" y="${py(value)+4}">${n(value,3)}</text>`).join("")}<text x="8" y="22">kWh/m²/day</text><text x="44" y="205">${n(minX)} °C</text><text x="462" y="205">${n(maxX)} °C</text></svg><div class="mini-stats"><span>Validated days <b>${points.length}</b></span><span>Observed outdoor span <b>${n(outdoorSpan)} °C</b></span><span>Regression <b>${modelValid?`Validated · R² ${n(r2,3)}`:"Insufficient validated data"}</b></span><span>Observed degree-days (18 °C) <b>${n(degreeDays,1)}</b></span><span>Annual/season electricity <b>${annualReady&&annual!=null?n(annual)+" kWh":"Incomplete period"}</b></span><span>Thermal output / COP <b>Unavailable</b></span><span>Design day <b>Unavailable</b></span></div><p class="muted">Observed electrical demand only. A fit requires at least ${minimumPoints} qualified days, ${n(minimumSpan)} °C outdoor span and R² ≥ ${n(minimumR2,2)}. Confirmed and uncertain heating remain separate in daily evidence. No physical balance point, thermal output, COP, design-day capacity or short-period annual extrapolation is inferred.</p>${diagnostics}</div>`;
  }

  responseCurve(points, {kind="heating", thermal=false}={}) {
    const valueFor=(point)=>kind==="cooling"?(point.ac_cooling_kwh??point.ac_cooling_known_subtotal_kwh):(point.whole_house_heating_kwh??point.whole_house_heating_known_subtotal_kwh);
    const validOutdoor=(point)=>point.outdoor_mean_c!=null&&Number.isFinite(Number(point.outdoor_mean_c))&&![-55,155].includes(Number(point.outdoor_mean_c))&&point.outdoor_coverage_percent!=null&&Number(point.outdoor_coverage_percent)>=Number(this.responseProfileData?.minimum_temperature_coverage_percent??95);
    const missingOutdoor=thermal?[]:(points||[]).filter((point)=>valueFor(point)!=null&&!validOutdoor(point));
    const fallback=missingOutdoor.length?`<div class="table-wrap"><p class="muted">Daily electricity by date — not a temperature-response curve (outdoor evidence unavailable or incomplete).</p><table><thead><tr><th>Date</th><th>Known electricity kWh</th><th>Evidence</th></tr></thead><tbody>${missingOutdoor.map((point)=>`<tr><td>${esc(point.local_date)}</td><td>${n(valueFor(point),2)}</td><td>${(kind==="cooling"?point.ac_cooling_kwh:point.whole_house_heating_kwh)==null?"Partial known subtotal":"Complete classification"}</td></tr>`).join("")}</tbody></table></div>`:"";
    const usable=(points||[]).filter((point)=>thermal?point.outdoor_mean_c!=null:validOutdoor(point));
    if(!usable.length)return `<div class="empty">No matched measured intervals with a validated outdoor temperature.</div>${fallback}`;
    const values=usable.flatMap((point)=>thermal
      ? [point[`${kind}_electricity_kwh`],point[`${kind}_thermal_delta_kwh`]].filter((value)=>value!=null)
      : [valueFor(point)].filter((value)=>value!=null));
    if(!values.length)return `<div class="empty">Measurements exist, but this category is unavailable for the exact selected interval.</div>${fallback}`;
    if(kind==="cooling"&&!thermal&&values.every((value)=>Number(value)===0))return `<div class="empty">Measured AC cooling electricity: 0.0 kWh for the selected intervals.</div>`;
    const minX=Math.min(...usable.map((point)=>point.outdoor_mean_c)),maxX=Math.max(...usable.map((point)=>point.outdoor_mean_c));
    const maxY=Math.max(1,...values);const px=(value)=>45+(Number(value)-minX)*450/Math.max(1,maxX-minX);const py=(value)=>175-Number(value)*140/maxY;
    const numericAxes=this.axisTicks(0,maxY).map((value)=>`<g><line x1="45" x2="495" y1="${py(value)}" y2="${py(value)}"/><text x="4" y="${py(value)+4}">${n(value,1)} kWh</text></g>`).join("")+this.axisTicks(minX,maxX).map((value)=>`<g><line x1="${px(value)}" x2="${px(value)}" y1="35" y2="175"/><text x="${px(value)}" y="202" text-anchor="middle">${n(value,1)} °C</text></g>`).join("");
    const marks=numericAxes+usable.map((point)=>{
      if(thermal){const electricity=point[`${kind}_electricity_kwh`],heat=point[`${kind}_thermal_delta_kwh`],cop=point[`${kind}_cop`];return `${electricity==null?"":`<circle class="electric" cx="${px(point.outdoor_mean_c)}" cy="${py(electricity)}" r="5"><title>${n(point.outdoor_mean_c)} °C · electricity ${n(electricity,2)} kWh · ${esc(point.start_utc)}–${esc(point.end_utc)}</title></circle>`}${heat==null?"":`<rect class="thermal" x="${px(point.outdoor_mean_c)-5}" y="${py(heat)-5}" width="10" height="10"><title>${n(point.outdoor_mean_c)} °C · measured thermal ${n(heat,2)} kWh thermal</title></rect>`}${cop==null?"":`<text class="cop-label" x="${px(point.outdoor_mean_c)+7}" y="${py(heat??electricity)-7}">Interval COP ${n(cop,2)}</text>`}`;}
      const total=valueFor(point),devices=kind==="cooling"?(point.cooling_units||[]):(point.heat_pumps||[]).concat(point.air_conditioners||[]),estimated=kind!=="cooling"&&devices.some(item=>Number(item.assumed_kwh||0)>0||Number(item.selected_kwh||0)>0||Number(item.estimated_kwh||0)>0||["uncertain","estimated"].includes(item.quality)),complete=(kind==="cooling"?point.ac_cooling_kwh:point.whole_house_heating_kwh)!=null&&!estimated,cutoff=kind!=="cooling"&&point.calendar_period_finalized===false&&point.complete_through_cutoff===true&&devices.length>0&&devices.every(item=>item.electricity_kwh!=null&&item.heating_evidence_complete===true);const contributions=devices.map((item)=>`${item.display_name}: ${n(item.electricity_kwh,2)} kWh (${item.quality||"unknown quality"}, coverage ${n(item.coverage_percent,0)}%)`).join(" · ");return total==null?"":`<circle cx="${px(point.outdoor_mean_c)}" cy="${py(total)}" r="6" style="fill:${complete?"#238ee8":"#fff"};stroke:${complete?"#fff":"#d97706"};stroke-width:2"><title>${esc(point.local_date)} · ${complete?"Complete":cutoff?"Provisional through cutoff":estimated?"Estimated or assumed heating":"Partial known subtotal"}${cutoff&&estimated?" · estimated or assumed heating":""} · ${n(point.outdoor_mean_c)} °C (${n(point.outdoor_coverage_percent,0)}% coverage) · ${n(total,2)} kWh · ${esc(contributions)} · normalized ${n(kind==="cooling"?point.normalized_cooling_kwh_m2_day:point.normalized_heating_kwh_m2_day,3)} kWh/m²/day</title></circle>`;
    }).join("");
    return `<svg viewBox="0 0 530 210" class="chart response-curve" style="overflow:hidden;max-width:100%" role="img" aria-label="${thermal?`Ecodan ${kind} measured electricity thermal energy and COP`:kind==="cooling"?"Air conditioner cooling electricity versus outdoor temperature":"Whole house heating electricity versus outdoor temperature"}"><line x1="45" x2="495" y1="175" y2="175"/>${marks}<text x="7" y="38">${n(maxY,1)} kWh</text></svg><div class="legend">${thermal?'<i class="dot electric"></i>Electricity <i class="dot thermal"></i>Measured thermal · COP is ratio on the exact interval':'Filled: complete · outlined: partial known subtotal'}</div>${fallback}`;
  }

  axisTicks(minimum, maximum, count=4) {
    const min=Number.isFinite(Number(minimum))?Number(minimum):0,max=Number.isFinite(Number(maximum))?Number(maximum):1;
    const span=Math.max(.000001,max-min);return Array.from({length:count+1},(_,index)=>min+span*index/count);
  }

  monthlyHistogram() {
    const report=this.monthlyReport;if(!report?.rows?.length)return `<div class="empty">Monthly evidence has not loaded.</div>`;
    const catalog=new Map((report.metric_catalog||[]).map((item)=>[item.id,item]));
    const selected=(this.monthlyMetricIds||[]).map((id)=>catalog.get(id)).filter(Boolean);
    const energy=selected.filter((item)=>item.axis==="energy"),cop=selected.filter((item)=>item.axis==="cop"),percent=selected.filter((item)=>item.axis==="percent"||item.axis==="normalized");
    const colors=["#ef4444","#f59e0b","#238ee8","#159b5b","#8b5cf6","#14b8a6","#8b9bb0","#ec4899"];
    const width=1100,left=66,right=52,top=30,bottom=72,height=350,plotWidth=width-left-right,plotHeight=height-top-bottom;
    const step=plotWidth/report.rows.length;
    const energyValues=report.rows.flatMap((row)=>energy.map((metric)=>row[metric.id]).filter((value)=>value!=null).map(Number));
    const energyMin=Math.min(0,...energyValues),energyMax=energyValues.length?Math.max(0,...energyValues):0;
    const energyY=(value)=>top+(energyMax-Number(value))*plotHeight/Math.max(1,energyMax-energyMin);
    const zeroY=energyY(0);const barWidth=Math.max(2,Math.min(12,step*.72/Math.max(1,energy.length)));
    const energyTicks=!energyValues.length?[]:(energyMin===energyMax?[energyMin]:this.axisTicks(energyMin,energyMax));const grid=energyTicks.map((value)=>`<g><line x1="${left}" x2="${width-right}" y1="${energyY(value)}" y2="${energyY(value)}"/><text x="4" y="${energyY(value)+4}">${n(value,1)} kWh</text></g>`).join("");
    const bars=report.rows.flatMap((row,rowIndex)=>energy.map((metric,metricIndex)=>{const value=row[metric.id];if(value==null)return "";const x=left+step*rowIndex+step/2-(energy.length*barWidth)/2+metricIndex*barWidth;const y=energyY(Math.max(0,Number(value))),heightValue=Math.abs(energyY(Number(value))-zeroY);const reference=metric.group==="recovered_reference",recovered=metric.group==="recovered"||reference;const evidence=recovered?` · ${reference?"overlapping historical reference; non-additive":"provisional partial"}; mapping unverified · ${recoveryCoverage(row.recovered_metric_evidence?.[metric.id]||[])} · excluded ${exclusionSummary(row.recovered_excluded||[])}`:"";const assumed=row.ecodan_assumed_heating_kwh==null?"":` · assumed heating ${n(row.ecodan_assumed_heating_kwh,3)} kWh (${n(row.ecodan_assumed_heating_percent,2)}%)`;return `<rect class="monthly-bar" x="${x}" y="${Number(value)>=0?y:zeroY}" width="${Math.max(1,barWidth-1)}" height="${Math.max(1,heightValue)}" fill="${colors[metricIndex%colors.length]}" ${reference?'opacity="0.3" stroke="#222" stroke-dasharray="1 3"':recovered?'opacity="0.5" stroke="#222" stroke-dasharray="3 2"':""}><title>${esc(row.month)} · ${esc(metric.label)}: ${n(value,3)} ${esc(metric.unit)} · ${esc(row.quality)}${assumed}${esc(evidence)} · cutoff ${esc(row.snapshot_cutoff_utc||row.energy_period_end_utc||"unavailable")}</title></rect>`;})).join("");
    const copValues=report.rows.flatMap((row)=>cop.map((metric)=>row[metric.id]).filter((value)=>value!=null).map(Number));const copMax=copValues.length?Math.max(0,...copValues):0;const copY=(value)=>top+(copMax-Number(value))*plotHeight/Math.max(1,copMax);
    const copLines=cop.map((metric,index)=>{const points=report.rows.map((row,rowIndex)=>row[metric.id]==null?null:[left+step*rowIndex+step/2,copY(row[metric.id]),row]).filter(Boolean);return `${points.length>1?`<polyline class="monthly-line" stroke="${colors[(energy.length+index)%colors.length]}" points="${points.map((point)=>`${point[0]},${point[1]}`).join(" ")}"/>`:""}${points.map((point)=>`<circle class="monthly-point" fill="${colors[(energy.length+index)%colors.length]}" cx="${point[0]}" cy="${point[1]}" r="4"><title>${esc(point[2].month)} · ${esc(metric.label)}: ${n(point[2][metric.id],3)} · ${esc(metric.id.startsWith("provisional_")?point[2].provisional_cop_quality:point[2].primary_cop_quality)}${metric.id.startsWith("provisional_")?" · Controller-proportion estimate":` · assumed heating ${n(point[2].ecodan_assumed_heating_kwh,3)} kWh (${n(point[2].ecodan_assumed_heating_percent,2)}%)`}</title></circle>`).join("")}`;}).join("");
    const copAxis=copValues.length?(copMax===0?[0]:this.axisTicks(0,copMax)).map((value)=>`<text x="${width-right+5}" y="${copY(value)+4}">${n(value,1)} COP</text>`).join(""):"";
    const months=report.rows.map((row,index)=>`<text class="month-label" transform="translate(${left+step*index+step/2},${height-bottom+18}) rotate(45)">${esc(row.month)}</text>`).join("");
    const legend=selected.map((metric,index)=>`<span><i style="background:${colors[index%colors.length]}"></i>${esc(metric.label)} (${esc(metric.unit)})</span>`).join("");
    const percentChart=percent.map((metric,index)=>{const values=report.rows.map((row)=>row[metric.id]).filter((value)=>value!=null).map(Number);if(!values.length)return `<article class="monthly-percent"><h3>${esc(metric.label)} (${esc(metric.unit)})</h3><div class="empty">Unavailable for all 13 months.</div></article>`;const bound=Math.max(...values.map(Math.abs));const scale=Math.max(1,bound);const y=(value)=>85-Number(value)*60/scale;const ticks=bound===0?[0]:this.axisTicks(-bound,bound);return `<article class="monthly-percent"><h3>${esc(metric.label)} (${esc(metric.unit)})</h3><svg viewBox="0 0 1100 125" role="img" aria-label="${esc(metric.label)}"><line x1="${left}" x2="${width-right}" y1="${y(0)}" y2="${y(0)}"/>${ticks.map((value)=>`<text x="4" y="${y(value)+4}">${n(value,1)} ${esc(metric.unit)}</text>`).join("")}${report.rows.map((row,rowIndex)=>row[metric.id]==null?"":`<circle cx="${left+step*rowIndex+step/2}" cy="${y(row[metric.id])}" r="4" fill="${colors[(energy.length+cop.length+index)%colors.length]}"><title>${esc(row.month)} · ${n(row[metric.id],3)} ${esc(metric.unit)} · ${esc(row.quality)}</title></circle>`).join("")}</svg></article>`;}).join("");
    return `<div class="monthly-chart-wrap"><svg class="monthly-chart" viewBox="0 0 ${width} ${height}" role="img" aria-label="Rolling 13-month Ecodan energy and COP histogram">${grid}${energyValues.length?`<line x1="${left}" x2="${width-right}" y1="${zeroY}" y2="${zeroY}" class="zero-line"/>`:""}${bars}${copLines}${copAxis}${months}</svg><div class="monthly-legend">${legend}</div>${percentChart}</div>`;
  }

  monthlyTable() {
    const report=this.monthlyReport;if(!report?.rows)return "";const catalog=new Map((report.metric_catalog||[]).map((item)=>[item.id,item]));const selected=(this.monthlyMetricIds||[]).map((id)=>catalog.get(id)).filter(Boolean);
    return `<div class="table-wrap monthly-table"><table><thead><tr><th>Month</th>${selected.map((item)=>`<th>${esc(item.label)}<small>${esc(item.unit)}</small></th>`).join("")}<th>Cutoff / evidence</th><th>Quality</th></tr></thead><tbody>${report.rows.map((row)=>`<tr><td>${esc(row.month)}</td>${selected.map((item)=>`<td>${n(row[item.id],item.unit==="COP"?2:3)}</td>`).join("")}<td>${esc(row.snapshot_cutoff_utc||row.energy_period_end_utc||"Unavailable")}<br><small>${row.cutoff_match?"exactly matched":"not exactly matched"} · ${esc(row.snapshot_status)}</small></td><td><span class="quality ${esc(row.quality)}">${esc(row.quality)}</span></td></tr>`).join("")}</tbody></table></div>`;
  }

  monthlyView() {
    const report=this.monthlyReport;const catalog=report?.metric_catalog||[];const selected=new Set(this.monthlyMetricIds||[]);const heatPumps=this.equipment.filter((item)=>item.kind==="heat_pump");const edit=this.monthlyEdit||{};const ledger=(this.monthlyLedger?.snapshots||[]).filter(row=>row.source_reference!=="vendor_monthly_manual");
    const entryLocal=String(this.overviewData?.cutoff_local||"");const entryDefaultDate=entryLocal.slice(0,10);const entryDefaultTime=entryLocal.includes("T")?entryLocal.slice(11,19):"";
    const groupLabels={house_pv:"House electricity and PV",ecodan_shelly:"Ecodan Shelly electricity",ac_house:"AC and whole-house electricity",recovered:"Recovered provisional partial electricity",recovered_reference:"Overlapping historical references — non-additive",thermal:"Ecodan measured generated heat",primary_cop:"Primary Shelly COP",provisional_cop:"Provisional Monthly Shelly COP",vendor:"Controller comparison and diagnostics"};const groupFor=(item)=>item.id.startsWith("provisional_shelly_")&&item.axis==="cop"?"provisional_cop":item.group||"other";const groups=Object.groupBy?Object.groupBy(catalog,groupFor):catalog.reduce((all,item)=>{(all[groupFor(item)]??=[]).push(item);return all;},{});const metricGroups=Object.entries(groups).map(([group,items])=>`<fieldset class="metric-selector"><legend>${esc(groupLabels[group]||group)}</legend>${items.map((item)=>`<label><input type="checkbox" class="monthly-metric" value="${esc(item.id)}" ${selected.has(item.id)?"checked":""}>${esc(item.label)} <small>${esc(item.unit)}</small></label>`).join("")}</fieldset>`).join("");
    const controls=`<div class="monthly-controls"><label>End month <input class="monthly-end" type="month" value="${esc(this.monthlyEndMonth||"")}"></label><button class="primary monthly-apply">Load rolling 13 months</button><button class="primary monthly-csv">Export selected CSV</button><button class="primary monthly-csv-all">Export all metrics CSV</button><button class="monthly-select-all">Select All</button><button class="monthly-clear-all">Clear All</button></div>${this.monthlyCsvError?`<p class="warning" role="alert">CSV export failed: ${esc(this.monthlyCsvError)}</p>`:""}${metricGroups}`;
    const form=this.monthlyLedger?`<form class="thermal-form monthly-form"><input type="hidden" name="snapshot_id" value="${esc(edit.id||"")}"><label>Report month <input required type="month" name="report_month" value="${esc(edit.report_month||this.monthlyEndMonth||"")}"></label><label>Heat pump <select name="ecodan_equipment_id">${heatPumps.map((item)=>`<option value="${esc(item.equipment_id)}" ${edit.ecodan_equipment_id===item.equipment_id?"selected":""}>${esc(item.display_name)}</option>`).join("")}</select></label><label>Report cutoff date <input required type="date" name="cutoff_local_date" value="${esc(edit.cutoff_local_date||"")}"></label><label>Report cutoff time <input type="time" step="1" name="cutoff_local_time" value="${esc(edit.cutoff_local_time||"")}"></label><label>Cutoff certainty <select name="cutoff_certainty"><option value="exact" ${edit.cutoff_certainty==="exact"?"selected":""}>Exact date and time</option><option value="day_only" ${edit.cutoff_certainty!=="exact"&&edit.cutoff_certainty!=="unknown"?"selected":""}>Date only</option><option value="unknown" ${edit.cutoff_certainty==="unknown"?"selected":""}>Unknown cutoff</option></select></label><label>Entry date <input required type="date" name="entry_local_date" value="${esc(edit.entry_local_date||entryDefaultDate)}"></label><label>Entry time <input required type="time" step="1" name="entry_local_time" value="${esc(edit.entry_local_time||entryDefaultTime)}"></label><label>Status <select name="status"><option value="partial" ${edit.status!=="final"?"selected":""}>Partial / month-to-date</option><option value="final" ${edit.status==="final"?"selected":""}>Verified final full month</option></select></label><label>Heating produced (kWh thermal) <input type="number" min="0" step="any" name="heating_thermal_kwh" value="${esc(edit.heating_thermal_kwh??"")}"></label><label>DHW produced (kWh thermal) <input type="number" min="0" step="any" name="dhw_thermal_kwh" value="${esc(edit.dhw_thermal_kwh??"")}"></label><label>Ecodan-reported heating electricity <input type="number" min="0" step="any" name="vendor_heating_electricity_kwh" value="${esc(edit.vendor_heating_electricity_kwh??"")}"></label><label>Ecodan-reported DHW electricity <input type="number" min="0" step="any" name="vendor_dhw_electricity_kwh" value="${esc(edit.vendor_dhw_electricity_kwh??"")}"></label><label>Ecodan-reported combined electricity <input type="number" min="0" step="any" name="vendor_combined_electricity_kwh" value="${esc(edit.vendor_combined_electricity_kwh??"")}"></label><label>Ecodan-reported combined heat <input type="number" min="0" step="any" name="vendor_combined_thermal_kwh" value="${esc(edit.vendor_combined_thermal_kwh??"")}"></label><label>Report identity <input required name="meter_identity" value="${esc(edit.meter_identity||"monthly_report")}"></label><label>Source label <input required name="source_label" value="${esc(edit.source_label||"")}"></label><label>Screenshot / source reference <input name="source_reference" value="${esc(edit.source_reference||"")}"></label><label>Unit <select name="unit"><option>kWh</option><option>Wh</option><option>MWh</option></select></label><label>Note <input name="note" value="${esc(edit.note||"")}"></label><button class="primary" type="submit">${edit.id?"Save monthly revision":"Add monthly snapshot"}</button></form><div class="table-wrap"><table><thead><tr><th>Report / cutoff</th><th>Equipment</th><th>Produced H / DHW</th><th>Vendor electricity H / DHW</th><th>Status / source</th><th>Actions</th></tr></thead><tbody>${ledger.map((row)=>`<tr><td>${esc(row.report_month)} · ${esc(row.cutoff_local_date)} ${esc(row.cutoff_local_time||row.cutoff_certainty)}<br><small>entered ${esc(row.entry_local_date)} ${esc(row.entry_local_time)}</small></td><td>${esc(row.ecodan_equipment_id)}</td><td>${n(row.heating_thermal_kwh,3)} / ${n(row.dhw_thermal_kwh,3)}</td><td>${n(row.vendor_heating_electricity_kwh,3)} / ${n(row.vendor_dhw_electricity_kwh,3)}</td><td>${esc(row.status)} · ${esc(row.source_label)}</td><td><button class="monthly-edit" data-id="${row.id}">Edit</button> <button class="monthly-delete" data-id="${row.id}">Delete</button></td></tr>`).join("")||'<tr><td colspan="6">No monthly snapshots entered.</td></tr>'}</tbody></table></div>`:'<p class="muted">Administrator access is required to manage monthly report snapshots.</p>';
    return `<section><article class="card page-card"><div class="section-head"><div><h2>Rolling 13-Month Ecodan Analytics</h2><p>Shelly-classified electricity is primary. Vendor electricity and vendor COP are secondary comparisons.</p></div></div><p class="muted">PROVISIONAL: Measured Shelly electricity allocated using controller heating/DHW proportions. Not a verified operating-mode split.</p>${controls}<p class="muted">Excluded ${esc(exclusionSummary((this.monthlyReport?.rows||[]).flatMap(row=>row.recovered_excluded||[])))}. Overlapping references are non-additive.</p>${this.monthlyHistogram()}${this.monthlyTable()}</article><article class="card page-card"><h2>Monthly / Month-to-Date Ecodan report snapshots</h2><p class="muted">This form records per-period report values. It is separate from cumulative lifetime thermal meter observations. Blank fields remain unavailable.</p>${form}</article>${this.ftcMonthlyView()}</section>`;
  }

  ftcMonthlyView() {
    if(!this.monthlyLedger)return '';
    const edit=this.ftcEdit||{}, rows=(this.monthlyLedger.snapshots||[]).filter(row=>row.source_reference==="vendor_monthly_manual");
    const hp=this.equipment.filter(item=>item.kind==="heat_pump");
    const fields=[["heating_thermal_kwh","Heating production"],["dhw_thermal_kwh","DHW production"],["vendor_heating_electricity_kwh","Heating electricity"],["vendor_dhw_electricity_kwh","DHW electricity"],["vendor_combined_thermal_kwh","Controller total production (optional)"],["vendor_combined_electricity_kwh","Controller total electricity (optional)"]];
    const difference=(row,total,a,b)=>row[total]!=null&&row[a]!=null&&row[b]!=null?n(Number(row[total])-Number(row[a])-Number(row[b]),3):"Unavailable";
    return `<article class="card page-card"><h2>Monthly Ecodan FTC totals</h2><p>Calendar-month controller totals, separate from cumulative meter readings. Vendor COP is separate from Shelly COP. Existing cumulative readings are not changed.</p>${this.ftcError?`<p role="alert" class="warning">${esc(this.ftcError)}</p>`:""}${this.ftcNotice?`<p role="status">${esc(this.ftcNotice)}</p>`:""}<form class="thermal-form ftc-form"><input type="hidden" name="snapshot_id" value="${esc(edit.id||"")}"><label>Heat pump <select required name="ecodan_equipment_id">${hp.map(item=>`<option value="${esc(item.equipment_id)}" ${edit.ecodan_equipment_id===item.equipment_id?"selected":""}>${esc(item.display_name)}</option>`).join("")}</select></label><label>Month <input required type="month" name="report_month" value="${esc(edit.report_month||this.monthlyEndMonth||"")}"></label>${fields.map(([id,label])=>`<label>${label} (kWh)<input type="number" min="0" step="any" name="${id}" value="${esc(edit[id]??"")}"></label>`).join("")}<label>Source <input required name="source_label" value="${esc(edit.source_label||"")}"></label><label>Controller identity <input required name="meter_identity" value="${esc(edit.meter_identity||"")}"></label><label>Note <input name="note" value="${esc(edit.note||"")}"></label><button class="primary" type="submit">${edit.id?"Save FTC revision":"Save monthly totals"}</button></form><div class="table-wrap"><table><thead><tr><th>Month / equipment</th><th>Heating / DHW production</th><th>Heating / DHW electricity</th><th>Controller totals / differences</th><th>Source</th><th>Actions</th></tr></thead><tbody>${rows.map(row=>`<tr><td>${esc(row.report_month)} / ${esc(row.ecodan_equipment_id)}</td><td>${n(row.heating_thermal_kwh,3)} / ${n(row.dhw_thermal_kwh,3)}</td><td>${n(row.vendor_heating_electricity_kwh,3)} / ${n(row.vendor_dhw_electricity_kwh,3)}</td><td>Thermal ${n(row.vendor_combined_thermal_kwh,3)} (difference ${difference(row,"vendor_combined_thermal_kwh","heating_thermal_kwh","dhw_thermal_kwh")})<br>Electricity ${n(row.vendor_combined_electricity_kwh,3)} (difference ${difference(row,"vendor_combined_electricity_kwh","vendor_heating_electricity_kwh","vendor_dhw_electricity_kwh")})</td><td>${esc(row.source_label)} / ${esc(row.meter_identity)}${row.possible_cumulative_duplicates?.length?'<br><strong>Possible duplicate cumulative reading — review the cumulative readings section; no records were changed.</strong>':''}</td><td><button class="ftc-edit" data-id="${row.id}">Edit</button> <button class="ftc-delete" data-id="${row.id}">Delete</button></td></tr>`).join("")||'<tr><td colspan="6">No FTC monthly totals.</td></tr>'}</tbody></table></div></article>`;
  }

  wholeHouseEnergyCard() {
    const selectedRecord=this.selectedRecord()||{};const energy=selectedRecord.energy||{};const thermal=this.v02Report?.ecodan_space_heating||[];
    if(energy.known_household_kwh==null)energy.known_household_kwh=selectedRecord.known_household_kwh;
    const measuredSubtotal=(field)=>{const values=thermal.map((item)=>item[field]).filter((value)=>value!=null).map(Number);return values.length?{value:values.reduce((sum,value)=>sum+value,0),count:values.length}:null;};
    const heat=measuredSubtotal("heating_thermal_delta_kwh"),dhw=measuredSubtotal("dhw_thermal_delta_kwh");
    const hpEstimated=energy.estimated_heat_pump_heating_kwh;const hpHeating=hpEstimated===null||Number(hpEstimated||0)>0||Number(energy.assumed_heat_pump_heating_kwh||0)>0?null:addNullable(energy.confirmed_heat_pump_heating_kwh,energy.assumed_heat_pump_heating_kwh);const hpKnown=hpEstimated===undefined?addNullable(energy.known_confirmed_heat_pump_heating_kwh,energy.known_assumed_heat_pump_heating_kwh):addNullable(energy.known_confirmed_heat_pump_heating_kwh,energy.known_assumed_heat_pump_heating_kwh,hpEstimated);
    const acRows=(energy.equipment||[]).filter((item)=>item.kind==="air_conditioner"),acComplete=acRows.length&&acRows.every((item)=>item.classification_complete);const acKnown=acRows.some(item=>[item.known_confirmed_heating_kwh,item.known_selected_heating_kwh,item.known_estimated_heating_kwh].some(value=>value!=null))?acRows.reduce((sum,item)=>sum+Number(item.known_confirmed_heating_kwh||0)+Number(item.known_selected_heating_kwh||0)+Number(item.known_estimated_heating_kwh||0),0):null;const acHeating=acComplete?acKnown:null;
    const thermalEvidence=(item)=>item?`${n(item.value)} kWh thermal <span class="quality partial">${item.count} exact interval(s); not a filled period total</span>`:`<span class="missing">Unavailable</span>`;
    const month=this.fullCalendarMonth(this.selectedPeriod),snapshot=month===this.selectedMonthReport?.month?this.selectedMonthReport:null;
    const source=(this.monthlyLedger?.snapshots||[]).filter((item)=>item.report_month===month).map((item)=>[item.source_label,item.source_reference].filter(Boolean).join(" · ")).join(", ");
    const thermalDifference=snapshot?.vendor_combined_thermal_kwh!=null&&snapshot?.ecodan_total_generated_thermal_kwh!=null?Number(snapshot.vendor_combined_thermal_kwh)-Number(snapshot.ecodan_total_generated_thermal_kwh):null;
    const controller=month?`<section><h3>Controller-reported monthly thermal production · ${esc(month)}</h3><p>Heating ${n(snapshot?.heating_thermal_kwh,1)} kWh thermal · DHW ${n(snapshot?.dhw_thermal_kwh,1)} kWh thermal · controller combined ${n(snapshot?.vendor_combined_thermal_kwh,1)} kWh thermal</p><p class="muted">Status ${esc(snapshot?.snapshot_status||"unavailable")} · cutoff ${esc(snapshot?.snapshot_cutoff_utc||"unavailable")} · source ${esc(source||"monthly controller snapshot")} · quality ${esc(snapshot?.quality||"unavailable")}. Category sum ${n(snapshot?.ecodan_total_generated_thermal_kwh,1)} kWh thermal; controller combined minus category sum ${n(thermalDifference,1)} kWh thermal. Monthly reports are not matched interval measurements.</p></section>`:"";
    const hpDiagnostics=(energy.equipment||[]).filter(item=>item.kind==='heat_pump').map(item=>{const allocation=selectedRecord.allocations?.[item.equipment_id]||{},categories=allocation.known_categories||allocation.categories||{};return `<li>${esc(item.display_name||item.equipment_id)}: confirmed ${n(item.known_confirmed_heating_kwh,2)} kWh · reported assumed ${n(item.known_assumed_heating_kwh,2)} kWh · estimated heating ${n(item.known_estimated_hp_heating_kwh,2)} kWh · confirmed DHW ${n(item.known_dhw_kwh,2)} kWh · estimated DHW ${n(item.known_estimated_dhw_kwh,2)} kWh · idle ${n(item.known_idle_kwh,2)} kWh · raw unknown ${n(categories.unknown,2)} kWh · residual ${n(item.residual_kwh,2)} kWh · classification coverage ${n(item.coverage_percent,1)}% · meter reconciliation ${item.operational_reconciliation?.within_target===true?"within 1% target":item.operational_reconciliation?.within_target===false?"outside 1% target":"unavailable"}</li>`;}).join('');
    return `<article class="card page-card"><h2><ha-icon icon="mdi:home-lightning-bolt-outline"></ha-icon>Whole-House Energy / Toplotni profil hiše</h2><div class="table-wrap"><table><thead><tr><th>Energy path</th><th>Electricity</th><th>Measured interval thermal</th><th>Evidence</th></tr></thead><tbody><tr><td>Whole-house electricity</td><td>${this.evidence(energy.household_kwh,energy.known_household_kwh)}</td><td>—</td><td>physical household balance; missing remains unavailable</td></tr><tr><td>Ecodan space heating</td><td>${this.evidence(hpHeating,hpKnown)}</td><td>${thermalEvidence(heat)}</td><td>classified Shelly meter / fully contained cumulative intervals</td></tr><tr><td>Ecodan DHW</td><td>${this.evidence(energy.dhw_kwh,energy.known_operational_dhw_kwh??energy.known_dhw_kwh)}</td><td>${thermalEvidence(dhw)}</td><td>matched intervals only</td></tr><tr><td>AC heating</td><td>${this.evidence(acHeating,acKnown)}</td><td><span class="missing">Unavailable</span></td><td>AC thermal output unavailable</td></tr><tr><td>AC cooling</td><td>${this.evidence(energy.cooling_kwh,energy.known_cooling_kwh)}</td><td><span class="missing">Unavailable</span></td><td>no AC COP inferred</td></tr><tr><td>Idle / other / unknown</td><td>${this.evidence(addNullable(energy.idle_kwh,energy.other_hvac_kwh,energy.unknown_kwh),addNullable(energy.known_idle_kwh,energy.known_other_hvac_kwh,energy.unknown_kwh))}</td><td>—</td><td>preserved separately</td></tr></tbody></table></div><p class="quality partial">Whole-house thermal total is unavailable while AC thermal output or interval coverage is missing. Known measured subtotals are shown without filling gaps.</p>${hpDiagnostics?`<details><summary>Heat pump classification evidence</summary><p>Unknown electricity and signed residual remain separate from estimated heating and DHW. Do not add them again to the measured meter total. Missing intervals and coverage remain subject to the selected period quality.</p><ul>${hpDiagnostics}</ul></details>`:""}${controller}</article>`;
  }

  monthlyProfileComplete(row) {
    return row.period_coverage?.allocation_coverage?.complete===true&&row.period_coverage?.date_coverage?.complete_through_available_cutoff===true&&row.period_coverage?.date_coverage?.complete!==false;
  }

  monthlyProfileClassified(row,key) {
    const knownKey={ecodan_heating_electricity_kwh:"known_ecodan_heating_electricity_kwh",ecodan_dhw_electricity_kwh:"known_ecodan_dhw_electricity_kwh",ac_heating_electricity_kwh:"known_ac_heating_electricity_kwh",ac_cooling_electricity_kwh:"known_ac_cooling_electricity_kwh",whole_house_heating_electricity_kwh:"known_whole_house_heating_electricity_kwh"};
    const complete=this.monthlyProfileComplete(row),value=complete?row[key]:((row[knownKey[key]]??null)>0?row[knownKey[key]]:null);
    return key==='ecodan_dhw_electricity_kwh'&&value===0&&!(complete&&row.ecodan_dhw_zero_proven)?null:value;
  }

  monthlyHouseProfile() {
    const rows=this.monthlyReport?.rows||[],area=Number(this.overviewData?.floor_area_m2),normalize=this.monthlyProfileNormalized;
    const outdoorRows=this.profileOutdoorRows||[];
    const number=(v)=>v==null?"Unavailable":n(v,2);
    const complete=(row)=>this.monthlyProfileComplete(row);
    const classified=(row,key)=>this.monthlyProfileClassified(row,key);
    const classifiedDhw=(row)=>classified(row,"ecodan_dhw_electricity_kwh");
    const divided=(value)=>value!=null&&area>0?Number(value)/area:null;
    const normalized=(value)=>normalize?divided(value):value;
    const sections=[{title:"Space-heating electricity by equipment",unit:"kWh",series:[["Ecodan (includes assumed)",(r)=>classified(r,"ecodan_heating_electricity_kwh")],["AC (includes selected/estimated)",(r)=>classified(r,"ac_heating_electricity_kwh")]]},{title:"Whole-house space-heating electricity",unit:normalize?"kWh/m²/month":"kWh",series:[["Whole-house",(r)=>normalized(classified(r,"whole_house_heating_electricity_kwh"))]]},{title:"Ecodan space-heating generated thermal energy",unit:normalize?"kWh thermal/m²/month":"kWh thermal",series:[["Heating",(r)=>normalized(r.heating_thermal_kwh)]]},{title:"Ecodan DHW generated thermal energy",unit:"kWh thermal",series:[["DHW",(r)=>r.dhw_thermal_kwh]]},{title:"DHW electricity — alternative evidence, not additive",unit:"kWh",series:[["Classified Shelly DHW",classifiedDhw],["Provisional Shelly DHW",(r)=>r.provisional_shelly_dhw_electricity_kwh],["Vendor-reported DHW",(r)=>r.vendor_dhw_electricity_kwh]]},{title:"AC cooling electricity",unit:"kWh",series:[["AC cooling",(r)=>classified(r,"ac_cooling_electricity_kwh")]]}];
    sections[0].series.push(["Recovered provisional Ecodan assumed",r=>r.recovered_ecodan_assumed_heating_kwh],["Recovered provisional AC selected heat",r=>r.recovered_ac_selected_heating_kwh]);
    sections[4].series.push(["Recovered provisional DHW",r=>r.recovered_ecodan_dhw_kwh]);
    sections[5].series.push(["Recovered provisional AC selected cooling",r=>r.recovered_ac_selected_cooling_kwh]);
    sections.push({title:"Recovered provisional Ecodan meter and unknown — not additive",unit:"kWh",series:[["Recovered provisional Ecodan meter",r=>r.recovered_ecodan_meter_kwh],["Recovered provisional Ecodan unknown",r=>r.recovered_ecodan_unknown_kwh]]});
    sections.push({title:"Recovered provisional AC meter and unknown — not additive",unit:"kWh",series:[["Recovered provisional AC meter",r=>r.recovered_ac_meter_kwh],["Recovered provisional AC unknown",r=>r.recovered_ac_unknown_kwh]]});
    sections.push({title:"Overlapping Ecodan historical references — non-additive",unit:"kWh",series:[["Historical reference Ecodan meter",r=>r.recovered_reference_ecodan_meter_kwh],["Historical reference assumed heat",r=>r.recovered_reference_ecodan_assumed_heating_kwh],["Historical reference DHW",r=>r.recovered_reference_ecodan_dhw_kwh],["Historical reference unknown",r=>r.recovered_reference_ecodan_unknown_kwh]]});
    sections.push({title:"Overlapping AC historical references — non-additive",unit:"kWh",series:[["Historical reference AC meter",r=>r.recovered_reference_ac_meter_kwh],["Historical reference AC heat",r=>r.recovered_reference_ac_selected_heating_kwh],["Historical reference AC cooling",r=>r.recovered_reference_ac_selected_cooling_kwh],["Historical reference AC unknown",r=>r.recovered_reference_ac_unknown_kwh]]});
    sections.push({title:"Recovered Ecodan confirmed heating — provisional evidence",unit:"kWh",series:[["Recovered provisional confirmed heat",r=>r.recovered_ecodan_confirmed_heating_kwh],["Historical reference confirmed heat",r=>r.recovered_reference_ecodan_confirmed_heating_kwh]]});
    const chart=(section)=>{const width=Math.max(520,rows.length*65),step=(width-45)/Math.max(1,rows.length),max=Math.max(1,...rows.flatMap((row)=>section.series.map(([,get])=>Number(get(row))||0)));return `<section><h3>${esc(section.title)} · ${esc(section.unit)}</h3><div style="max-width:100%;overflow-x:auto"><svg viewBox="0 0 ${width} 180" style="width:100%;min-width:${width}px;height:180px" role="img" aria-label="${esc(section.title)}">${[0,.25,.5,.75,1].map(v=>`<g><line x1="40" x2="${width-5}" y1="${145-v*120}" y2="${145-v*120}" stroke="var(--divider-color,#b9c6d5)"/><text x="2" y="${149-v*120}" font-size="9" fill="var(--secondary-text-color,#65728a)">${n(max*v,normalize?2:1)}</text></g>`).join("")}${rows.map((row,i)=>section.series.map(([name,get],j)=>{const value=get(row);if(value==null)return "";const bw=step*.75/section.series.length,partial=name.startsWith("Recovered provisional")||name.startsWith("Historical reference")||!complete(row)&&["Ecodan (includes assumed)","AC (includes selected/estimated)","Classified Shelly DHW","AC cooling","Whole-house"].includes(name);return `<rect x="${40+i*step+j*bw}" y="${145-Number(value)*120/max}" width="${Math.max(1,bw-1)}" height="${Number(value)*120/max}" fill="${["#ef4444","#238ee8","#159b5b"][j%3]}" ${name.startsWith("Historical reference")?'opacity="0.3" stroke="#222" stroke-dasharray="1 3"':partial?'opacity="0.5" stroke="#222" stroke-dasharray="3 2"':""}><title>${esc(row.month)} · ${esc(name)}: ${n(value,3)} ${esc(section.unit)} · ${partial?"Partial known subtotal · ":""}${esc(row.quality)} · ${esc(row.snapshot_status)} · ${row.available_daily_dates?.length??"?"} recorded dates${name.startsWith("Recovered provisional")||name.startsWith("Historical reference")?` · non-additive reference where overlapping · unverified mapping · source and coverage ${esc(recoveryCoverage(Object.values(row.recovered_metric_evidence||{}).flat()))} · exclusions ${esc(exclusionSummary(row.recovered_excluded||[]))}`:""}</title></rect>`;}).join("")+`<text x="${40+i*step+step/2}" y="165" text-anchor="middle" font-size="9">${esc(row.month)}</text>`).join("")}</svg></div><div class="legend">${section.series.map(([name],i)=>`<span><i class="dot" style="display:inline-block;background:${["#ef4444","#238ee8","#159b5b"][i%3]}"></i>${esc(name)}</span>`).join("")} · faded dashed bars: partial; dotted bars: overlapping references, non-additive</div></section>`;};
    const table=rows.map((r)=>{const heating=classified(r,"whole_house_heating_electricity_kwh"),thermal=r.heating_thermal_kwh,outdoor=outdoorRows.find((item)=>item.key===r.month);const evidence=(key)=>{const value=key==="ecodan_dhw_electricity_kwh"?classifiedDhw(r):classified(r,key);return `${number(value)}${value!=null&&!complete(r)?' <span class="quality partial">Partial known subtotal</span>':""}`;};return `<tr><td>${esc(r.month)}</td><td>${number(outdoor?.mean)}${outdoor?.coverage!=null?` (${n(outdoor.coverage,0)}% coverage${outdoor.coverage<99.999?" · partial":""})`:""}</td><td>${evidence("ecodan_heating_electricity_kwh")}</td><td>${evidence("ac_heating_electricity_kwh")}</td><td>${evidence("whole_house_heating_electricity_kwh")}</td><td>${number(divided(heating))}${heating!=null&&!complete(r)?' <span class="quality partial">Partial known subtotal</span>':""}</td><td>${number(thermal)}</td><td>${number(divided(thermal))}</td><td>${evidence("ecodan_dhw_electricity_kwh")}</td><td>${number(r.provisional_shelly_dhw_electricity_kwh)}</td><td>${number(r.vendor_dhw_electricity_kwh)}</td><td>${number(r.dhw_thermal_kwh)}</td><td>${evidence("ac_cooling_electricity_kwh")}</td><td>Vendor ${number(r.vendor_dhw_cop)} / provisional ${number(r.provisional_shelly_dhw_cop)} / primary ${number(r.primary_dhw_cop)}</td>${["recovered_ecodan_meter_kwh","recovered_ecodan_assumed_heating_kwh","recovered_ecodan_dhw_kwh","recovered_ecodan_unknown_kwh","recovered_ac_selected_heating_kwh","recovered_ac_selected_cooling_kwh","recovered_ac_meter_kwh","recovered_ac_unknown_kwh","recovered_reference_ecodan_meter_kwh","recovered_reference_ecodan_assumed_heating_kwh","recovered_reference_ecodan_dhw_kwh","recovered_reference_ecodan_unknown_kwh","recovered_reference_ac_meter_kwh","recovered_reference_ac_selected_heating_kwh","recovered_reference_ac_selected_cooling_kwh","recovered_reference_ac_unknown_kwh"].map(key=>`<td>${number(r[key])}${r[key]!=null?` <span class="quality partial">${key.startsWith("recovered_reference_")?"Overlapping reference; non-additive":"Provisional partial"}</span>`:""}</td>`).join("")}<td>${esc(r.quality)} · snapshot ${esc(r.snapshot_status)}</td></tr>`;}).join("");
    return `<article class="card page-card"><h2>Monthly Whole-House Energy Summary</h2><p>Configured heated floor area: ${area>0?n(area,0)+" m²":"Unavailable"}. Change it in integration options if needed.</p><p class="warning">AC units provide measured electrical consumption, but do not provide measured heating or cooling thermal output. Therefore, total whole-house thermal energy delivered is unavailable without additional measurements or separately identified estimates. Ecodan-generated thermal energy is reported independently.</p><label><input class="profile-normalize" type="checkbox" ${normalize?"checked":""}> Normalize space-heating electricity and Ecodan space-heating thermal energy per m²/month</label><p class="muted">Partial known subtotals are labelled and do not represent complete monthly totals. Controller-proportion estimates are provisional. Snapshot status identifies partial month-to-date thermal figures.</p>${rows.length?sections.map(chart).join(""):'<div class="empty">Monthly evidence is unavailable.</div>'}<div class="table-wrap"><table><thead><tr>${["Month","Outdoor mean °C","Ecodan heating kWh","AC heating kWh","House heating kWh","House heating kWh/m²","Ecodan heating kWh thermal","Heating thermal kWh/m²","DHW Shelly kWh","DHW provisional kWh","DHW controller kWh","DHW kWh thermal","AC cooling kWh","DHW COP evidence","Recovered Ecodan meter","Recovered assumed heat","Recovered DHW","Recovered unknown","Recovered AC heat","Recovered AC cool","Recovered AC meter","Recovered AC unknown","Reference Ecodan meter","Reference assumed heat","Reference DHW","Reference Ecodan unknown","Reference AC meter","Reference AC heat","Reference AC cooling","Reference AC unknown","Quality / source"].map((label)=>`<th>${esc(label)}</th>`).join("")}</tr></thead><tbody>${table}</tbody></table></div><p class="muted">Provisional Ecodan heating: ${rows.map((r)=>`${esc(r.month)} ${number(r.provisional_shelly_heating_electricity_kwh)} kWh`).join(" · ")||"Unavailable"}. These estimates are not added to classified whole-house totals. Zero classified DHW requires complete mode evidence; alternative DHW estimates are not additive. Outdoor means use stored daily temperature summaries. Excluded ${esc(exclusionSummary(rows.flatMap(r=>r.recovered_excluded||[])))}.</p><button class="primary profile-csv">Export monthly fields CSV</button></article>`;
  }

  thermalView() {
    const daily=this.v02Report?.whole_house_heating||[];const thermal=this.v02Report?.ecodan_space_heating||[];
    return `${this.periodControls()}${this.wholeHouseEnergyCard()}<section class="grid equipment-charts"><article class="card"><h2>Whole-House Heating Electricity</h2>${this.responseCurve(daily,{kind:"heating"})}<h3>Whole-house heating versus outdoor temperature</h3>${this.scatterChart()}${this.recoveredHeatingChart()}${this.recoveryIntervalDiagnostics()}</article><article class="card"><h2>AC Cooling Electricity</h2>${this.responseCurve(this.v02Report?.ac_cooling||[],{kind:"cooling"})}</article></section>${this.monthlyHouseProfile()}${this.recoveredMonthlyTable()}${this.reconstructionView()}<section class="card page-card"><h2>Evidence and uncertainty</h2><p>Outdoor X-axis: <code>${esc(this.v02Report?.outdoor_source_id||"not configured")}</code>. Floor area ${n(this.v02Report?.floor_area_m2,0)} m². Electrical categories remain separate. AC thermal generation and AC COP are unavailable by design.</p><p class="muted">Measured thermal points are interval observations, not invented daily values. Missing source coverage remains missing.</p></section>`;
  }

  recoveredMonthlyTable() {
    const recovered=this.monthlyReport?.provisional_recovered;if(!recovered)return "";
    const rows=[...(recovered.rows||[]).map(r=>({...r,population:"Included provisional"})),...(recovered.reference_rows||[]).map(r=>({...r,population:"Overlapping reference (non-additive)"}))];
    const groups=[['Heating',['confirmed_heating','heating','heating_assumed','heating_selected','heating_estimated']],['DHW',['dhw']],['Cooling',['cooling','cooling_selected','cooling_estimated']],['Standby',['standby']],['Idle',['idle']],['Other HVAC',['other_hvac','dry_fan']],['Unknown',['unknown']]];
    const labels={confirmed_heating:'Confirmed',heating:'Heating',heating_assumed:'Assumed',heating_selected:'Selected',heating_estimated:'Estimated',dhw:'DHW',cooling:'Cooling',cooling_selected:'Selected',cooling_estimated:'Estimated',standby:'Standby',idle:'Idle',other_hvac:'Other HVAC',dry_fan:'Fan / dry',unknown:'Unknown'};
    const cell=(r,keys)=>{const values=keys.filter(k=>r.categories?.[k]!=null);return values.length?values.map(k=>`${esc(labels[k])}: ${n(r.categories[k],3)}`).join('<br>'):'Unavailable';};
    const names=new Map((this.equipment||[]).map(e=>[`equipment.${e.equipment_id}`,e.display_name||e.equipment_id]));
    const knownKeys=new Set(groups.flatMap(([,keys])=>keys));
    const content=rows.map(r=>{const other=Object.entries(r.categories||{}).filter(([key,value])=>!knownKeys.has(key)&&value!=null).map(([key,value])=>`${esc(key.replaceAll('_',' '))}: ${n(value,3)}`).join('<br>')||'Unavailable';const mapping=(r.mapping_statuses?.length?r.mapping_statuses:['historical mapping status unavailable']).map(esc).join(', ');return `<tr><td>${esc(r.month)}</td><td>${esc(names.get(r.source_key)||r.source_key)}<details><summary>Source details</summary><small>${esc(r.source_key)} · ${esc(r.source_entity_id||'Unavailable')}</small></details></td><td>${esc(r.population)}<br><small>${mapping}; recovery remains provisional</small></td><td>${n(r.days,0)}</td><td>${n(r.meter_kwh,3)}</td>${groups.map(([,keys])=>`<td>${cell(r,keys)}</td>`).join('')}<td>${n(r.residual_kwh,3)}${r.residual_unknown_days?` <small>(${n(r.residual_unknown_days,0)} days unavailable)</small>`:''}</td><td>${other}</td></tr>`;}).join('');
    const skipped=recovered.skipped||[],months=[...new Set([...rows.map(r=>r.month),...skipped.map(r=>String(r.local_date||'').slice(0,7)).filter(Boolean)])].sort();
    const exclusions=months.map(month=>{const entries=skipped.filter(r=>String(r.local_date||'').startsWith(month)),overlap=entries.filter(r=>r.reason==='existing_electrical_record').length;return `<li>${esc(month)}: ${entries.length-overlap} other excluded source-days; ${overlap} overlapping source-days shown as references when available.</li>`;}).join('');
    const undated=skipped.filter(r=>!r.local_date).length;
    return `<article class="card page-card"><h2>Recovered electricity — monthly evidence</h2><p>Included values are provisional partial subtotals. Overlapping references are non-additive and are never included in verified totals or COP. Scroll horizontally to see all categories; blank evidence is unavailable.</p><div class="table-wrap" style="max-width:100%;overflow-x:auto"><table><thead><tr><th>Month</th><th>Equipment</th><th>Evidence status</th><th>Source-days</th><th>Meter kWh</th>${groups.map(([label])=>`<th>${esc(label)} kWh</th>`).join('')}<th>Residual kWh</th><th>Other recorded categories kWh</th></tr></thead><tbody>${content||'<tr><td colspan="14">No recovered source rows available.</td></tr>'}</tbody></table></div><p>Exclusions below are grouped by month across the full rolling monthly report, not the selected dashboard period. Overlap entries also appear in the report’s skipped list and are counted separately here; they are not additional exclusions.</p><ul>${exclusions||'<li>No dated exclusions.</li>'}${undated?`<li>${undated} undated exclusions across the report.</li>`:''}</ul></article>`;
  }

  async loadTemperatureCopAnalysis() {
    const source=this.representativeSource("outdoor"),period=this.analysisPeriod||this.monthlyEndMonth;
    if(!source||!period){this.analysisData=null;this.refreshError="Configure a representative outdoor sensor and select a period.";this.render();return;}
    const year=period.slice(0,4),month=this.analysisMode==="year"?"12":period.slice(5,7);
    const start=this.analysisMode==="year"?`${year}-01-01`:`${year}-${month}-01`;
    const end=this.analysisMode==="year"?`${year}-12-31`:`${year}-${month}-${[31,(Number(year)%4===0&&(Number(year)%100!==0||Number(year)%400===0))?29:28,31,30,31,30,31,31,30,31,30,31][Number(month)-1]}`;
    try {
      const request=(resolution)=>this._hass.callWS({type:"home_energy_intelligence/temperature_timeline",start_date:start,end_date:end,resolution,source_ids:[source.source_id],analysis:true});
      const [daily,hourly,cop]=await Promise.all([request("daily"),request("hourly"),this._hass.callWS({type:"home_energy_intelligence/monthly_report",end_month:`${year}-${month}`,count:this.analysisMode==="year"?12:1})]);
      this.analysisData={daily,hourly,cop,source,mode:this.analysisMode,period};this.refreshError=null;
    }catch(error){this.analysisData=null;this.refreshError=error?.message||String(error);}
    this.render();
  }

  temperatureCopRows() {
    const data=this.analysisData;if(!data)return [];
    const source=data.source.source_id,groups=new Map();
    if(data.mode==="year")for(let month=1;month<=12;month++){const key=`${data.period.slice(0,4)}-${String(month).padStart(2,"0")}`;groups.set(key,{key,valid:0,expected:0,weighted:0,min:null,max:null,hours:[],qualities:[]});}
    for(const row of data.daily.intervals){const key=data.mode==="year"?row.local_date.slice(0,7):row.local_date;if(!groups.has(key))groups.set(key,{key,valid:0,expected:0,weighted:0,min:null,max:null,hours:[],qualities:[]});const group=groups.get(key),item=row.temperatures[source];group.qualities.push(item.quality);group.expected+=item.expected_seconds;group.valid+=item.valid_seconds;if(item.mean!=null&&item.valid_seconds>0)group.weighted+=item.mean*item.valid_seconds;if(item.minimum!=null)group.min=group.min==null?item.minimum:Math.min(group.min,item.minimum);if(item.maximum!=null)group.max=group.max==null?item.maximum:Math.max(group.max,item.maximum);}
    for(const row of data.hourly.intervals){const key=data.mode==="year"?row.local_date.slice(0,7):row.local_date,item=row.temperatures[source],group=groups.get(key);if(group&&item.mean!=null&&item.valid_seconds>0)group.hours.push([Number(item.mean),Number(item.valid_seconds)]);}
    const quantile=(items,p)=>{const sorted=[...items].sort((a,b)=>a[0]-b[0]),total=sorted.reduce((s,item)=>s+item[1],0),target=p*total;let cumulative=0;for(const item of sorted){cumulative+=item[1];if(cumulative>=target)return item[0];}return sorted.at(-1)?.[0]??null;};
    return [...groups.values()].map((group)=>{const observed=group.hours.reduce((s,item)=>s+item[1],0),complete=group.valid>0&&Math.abs(observed-group.valid)<1;return {...group,percentileAvailable:complete,mean:group.valid?group.weighted/group.valid:null,coverage:group.expected?100*group.valid/group.expected:null,low:this.analysisLower===0?group.min:complete?quantile(group.hours,this.analysisLower/100):null,high:this.analysisUpper===0?group.max:complete?quantile(group.hours,1-this.analysisUpper/100):null,cop:data.cop.rows.find((row)=>row.month===group.key.slice(0,7))};});
  }

  temperatureCopAnalysis() {
    const data=this.analysisData,rows=this.temperatureCopRows(),metrics=["vendor_heating_cop","vendor_dhw_cop","vendor_combined_cop","provisional_shelly_heating_cop","provisional_shelly_dhw_cop","provisional_shelly_combined_cop","primary_heating_cop","primary_dhw_cop","primary_combined_cop"];
    const labels=["Vendor heating","Vendor DHW","Vendor combined","Provisional Shelly heating","Provisional Shelly DHW","Provisional Shelly combined","Verified Primary heating","Verified Primary DHW","Verified Primary combined"];
    const controls=`<div class="monthly-controls"><label>View <select class="analysis-mode"><option value="month" ${this.analysisMode==="month"?"selected":""}>Month</option><option value="year" ${this.analysisMode==="year"?"selected":""}>Year</option></select></label><label>Period <input class="analysis-period" type="month" value="${esc(this.analysisPeriod||this.monthlyEndMonth||"")}"></label><button class="primary analysis-load">Load analysis</button><button class="primary analysis-export">Export CSV</button></div><label>Exclude lowest ${this.analysisLower}% <input class="analysis-low" type="range" min="0" max="20" step="1" value="${this.analysisLower}"></label> <label>Exclude highest ${this.analysisUpper}% <input class="analysis-high" type="range" min="0" max="20" step="1" value="${this.analysisUpper}"></label> <button class="analysis-reset">Reset temperature filtering</button><p class="muted">Percentiles of hourly mean temperatures, weighted by valid seconds (first value whose cumulative duration reaches the percentile). Missing subdaily evidence leaves adjusted boundaries unavailable.</p>${["Vendor COP","Provisional Shelly COP","Verified Primary COP"].map((group,g)=>`<fieldset class="metric-selector"><legend>${group}</legend>${metrics.slice(g*3,g*3+3).map((id,j)=>`<label><input type="checkbox" class="analysis-metric" value="${id}" ${this.analysisMetrics.includes(id)?"checked":""}><span style="display:inline-block;width:10px;height:10px;background:${["#238ee8","#f59e0b","#159b5b","#ef4444","#8b5cf6","#14b8a6","#64748b","#ec4899","#a16207"][g*3+j]}"></span>${labels[g*3+j]}</label>`).join("")}</fieldset>`).join("")}`;
    if(!data)return `<article class="card page-card"><h2>Temperature & COP Analysis</h2>${controls}<p>Load a period to view stored evidence.</p></article>`;
    const niceAxis=(min,max)=>{if(min===max){const pad=Math.max(.5,Math.abs(max)*.05);min-=pad;max+=pad;}const span=max-min,raw=span/4,power=10**Math.floor(Math.log10(raw)),fraction=raw/power,step=([1,2,2.5,5,10].find(v=>v>=fraction)||10)*power;return {min:Math.floor(min/step)*step,max:Math.ceil(max/step)*step,step};};
    const ticks=(axis)=>Array.from({length:Math.round((axis.max-axis.min)/axis.step)+1},(_,i)=>axis.min+i*axis.step);
    const values=rows.flatMap((row)=>[row.min,row.max,row.mean,row.low,row.high]).filter((v)=>v!=null&&Number.isFinite(Number(v))).map(Number),tempAxis=niceAxis(values.length?Math.min(...values):0,values.length?Math.max(...values):1),lo=tempAxis.min,hi=tempAxis.max,w=Math.max(360,rows.length*45+80),left=68,right=w-20,top=22,bottom=222,step=(right-left)/Math.max(1,rows.length),x=(i)=>left+step*(i+.5),y=(v)=>bottom-(Number(v)-lo)*(bottom-top)/(hi-lo);
    const segments=[];let segment=[];for(let i=0;i<rows.length;i++){if(rows[i].mean==null){if(segment.length)segments.push(segment);segment=[];}else segment.push([x(i),y(rows[i].mean)]);}if(segment.length)segments.push(segment);
    const temperature=`<svg class="analysis-plot" viewBox="0 0 ${w} 270" style="width:100%;min-width:${w}px" role="img" aria-label="Outdoor temperature">${ticks(tempAxis).map(v=>`<g><line class="analysis-grid" x1="${left}" x2="${right}" y1="${y(v)}" y2="${y(v)}"/><text x="${left-7}" y="${y(v)+4}" text-anchor="end">${n(v,tempAxis.step<1?2:1)} °C</text></g>`).join("")}${rows.map((row,i)=>row.low==null||row.high==null?"":`<rect x="${x(i)-step*.4}" y="${y(row.high)}" width="${step*.8}" height="${Math.max(0,y(row.low)-y(row.high))}" fill="#f59e0b" opacity=".2"><title>${esc(row.key)} · mean ${n(row.mean)} °C · raw ${n(row.min)}/${n(row.max)} · adjusted ${n(row.low)}/${n(row.high)} · coverage ${n(row.coverage)}%</title></rect>`).join("")}${segments.map((s)=>`<polyline points="${s.map((p)=>p.join(",")).join(" ")}" fill="none" stroke="#f59e0b" stroke-width="2"/>`).join("")}${rows.map((row,i)=>row.mean==null?"":`<circle cx="${x(i)}" cy="${y(row.mean)}" r="3" fill="#f59e0b"><title>${esc(row.key)} · mean ${n(row.mean)} °C · raw ${n(row.min)}/${n(row.max)} · adjusted ${n(row.low)}/${n(row.high)} · coverage ${n(row.coverage)}% · filters ${this.analysisLower}%/${this.analysisUpper}%</title></circle>`).join("")}${rows.map((row,i)=>`<text x="${x(i)}" y="250" text-anchor="middle" font-size="9">${esc(data.mode==="year"?row.key.slice(5):row.key.slice(8))}</text>`).join("")}</svg>`;
    const copRows=data.mode==="month"?[{key:data.period,cop:data.cop.rows[0]}]:rows,copValues=copRows.flatMap(row=>this.analysisMetrics.map(id=>row.cop?.[id]).filter(v=>v!=null&&Number.isFinite(Number(v))).map(Number)),copAxis=niceAxis(0,Math.max(0,...copValues)||1),copWidth=data.mode==="month"?360:w,copRight=copWidth-20,copStep=(copRight-left)/Math.max(1,copRows.length),copY=v=>bottom-Number(v)*(bottom-top)/copAxis.max;
    const hasSelectedCop=copRows.some(row=>this.analysisMetrics.some(id=>row.cop?.[id]!=null&&Number.isFinite(Number(row.cop[id]))));
    const bars=!hasSelectedCop?'<p class="empty">No selected COP evidence available.</p>':`<svg class="analysis-plot" viewBox="0 0 ${copWidth} 270" style="width:100%;min-width:${copWidth}px" role="img" aria-label="Monthly COP">${ticks(copAxis).map(v=>`<g><line class="analysis-grid" x1="${left}" x2="${copRight}" y1="${copY(v)}" y2="${copY(v)}"/><text x="${left-7}" y="${copY(v)+4}" text-anchor="end">${n(v,copAxis.step<1?2:1)}</text></g>`).join("")}${copRows.map((row,i)=>this.analysisMetrics.map((id,j)=>{const value=row.cop?.[id];if(value==null||!Number.isFinite(Number(value)))return "";const bw=Math.max(1,copStep*.8/Math.max(1,this.analysisMetrics.length));return `<rect x="${left+i*copStep+j*bw}" y="${copY(value)}" width="${bw-1}" height="${bottom-copY(value)}" fill="${["#238ee8","#f59e0b","#159b5b","#ef4444","#8b5cf6","#14b8a6","#64748b","#ec4899","#a16207"][metrics.indexOf(id)]}"><title>${esc(row.key)} · ${esc(labels[metrics.indexOf(id)])}: ${n(value,2)} COP</title></rect>`;}).join("")+`<text x="${left+i*copStep+copStep/2}" y="250" text-anchor="middle" font-size="9">${esc(row.key)}</text>`).join("")}</svg>`;
    const cells=(row)=>[row.key,row.min,row.low,row.mean,row.high,row.max,row.coverage,...metrics.map((id)=>data.mode==="year"?row.cop?.[id]:null),row.valid,row.expected,row.valid===0?"missing":row.valid<row.expected?"partial":row.qualities.includes("filtered")?"filtered":"complete"];
    const table=`<div class="table-wrap"><table><thead><tr>${["Period","Raw min °C","Adjusted min °C","Mean °C","Adjusted max °C","Raw max °C","Coverage %",...labels,"Valid seconds","Expected seconds","Data quality"].map((label)=>`<th>${esc(label)}</th>`).join("")}</tr></thead><tbody>${rows.map((row)=>`<tr>${cells(row).map((value)=>`<td>${value==null?"Unavailable":esc(typeof value==="number"?n(value,2):value)}</td>`).join("")}</tr>`).join("")}${data.mode==="month"?`<tr><td>Monthly COP · ${esc(data.period)}</td><td colspan="6">Monthly values</td>${metrics.map((id)=>`<td>${n(data.cop.rows[0]?.[id],2)}</td>`).join("")}<td colspan="3"></td></tr>`:""}</tbody></table></div>`;
    return `<article class="card page-card"><h2>Temperature & COP Analysis</h2>${controls}<p class="muted">Source: ${esc(data.source.entity_id||data.source.source_id)} · gaps are not interpolated · provisional COP is estimated.</p><div class="analysis-scroll"><h3>Outdoor temperature (°C)</h3>${temperature}<h3>COP by selected metric</h3>${bars}</div>${table}</article>`;
  }

  monthlyCopTemperatureChart(kind, rows) {
    const metric=kind==='dhw'?'provisional_shelly_dhw_cop':'provisional_shelly_heating_cop';
    const points=rows.map(row=>({row,outdoor:(this.copOutdoorRows||[]).find(item=>item.key===row.month)})).filter(({row,outdoor})=>row.snapshot_status==='final'&&row.provisional_cop_quality==='provisional_controller_proportions'&&row[metric]!=null&&Number.isFinite(Number(row[metric]))&&outdoor?.complete_dates&&outdoor.coverage>=95&&Number.isFinite(outdoor.mean));
    if(!points.length)return `<p class="muted">Unavailable: no final provisional monthly COP with a complete set of outdoor dates and at least 95% validated temperature coverage. Monthly estimates never create measured interval points.</p>`;
    const xs=points.map(p=>Number(p.outdoor.mean)),ys=points.map(p=>Number(p.row[metric])),xmin=Math.min(...xs)-1,xmax=Math.max(...xs)+1,ymax=Math.max(1,...ys)*1.15,px=x=>45+(x-xmin)*440/(xmax-xmin),py=y=>165-y*130/ymax;
    return `<p class="muted">Provisional Shelly monthly COP versus duration-weighted outdoor temperature; controller-proportion estimates, separate from Vendor and measured Primary COP. ${points.length===1?'One eligible month; no fitted curve.':'Monthly points only; no fitted trendline.'}</p><svg class="chart" viewBox="0 0 520 205" role="img" aria-label="Provisional monthly ${esc(kind)} COP versus outdoor temperature"><line x1="45" x2="485" y1="165" y2="165" stroke="currentColor"/>${this.axisTicks(0,ymax).map(v=>`<text x="3" y="${py(v)+4}">${n(v,1)}</text>`).join('')}${points.map(p=>`<circle cx="${px(p.outdoor.mean)}" cy="${py(p.row[metric])}" r="5"><title>${esc(p.row.month)} · ${n(p.outdoor.mean,2)} °C · Provisional Shelly COP ${n(p.row[metric],2)} · outdoor coverage ${n(p.outdoor.coverage,1)}% · ${esc(p.row.provisional_cop_quality)}</title></circle><text x="${px(p.outdoor.mean)}" y="${Math.max(12,py(p.row[metric])-8)}" text-anchor="middle">${esc(p.row.month)}</text>`).join('')}<text x="45" y="192">${n(xmin,1)} °C</text><text x="450" y="192">${n(xmax,1)} °C</text></svg>`;
  }

  async loadCopSimple() {
    const today=String(this.overviewData?.cutoff_local||'').slice(0,10),source=this.representativeSource('outdoor');
    if(!/^\d{4}-\d{2}-\d{2}$/.test(today)){this.copSimpleError='Home Assistant local cutoff is unavailable.';this.render();return;}
    const [year,month]=today.split('-').map(Number),index=year*12+month-1,firstIndex=index-23,first=`${Math.floor(firstIndex/12)}-${String(firstIndex%12+1).padStart(2,'0')}-01`;
    try{
      const monthly=await this._hass.callWS({type:'home_energy_intelligence/monthly_report',end_month:today.slice(0,7),count:24});
      let timeline=null,temperatureError=null;
      if(source){try{timeline=await this._hass.callWS({type:'home_energy_intelligence/temperature_timeline',start_date:first,end_date:today,resolution:'daily',source_ids:[source.source_id]});}catch(error){temperatureError=error?.message||String(error);}}
      this.copSimpleData={today,monthly,timeline,source,temperatureError};this.copSimpleError=null;
    }catch(error){this.copSimpleError=error?.message||String(error);this.copSimpleData=null;}
    this.render();
  }

  copSimpleModel() {
    const data=this.copSimpleData;if(!data)return null;
    const today=data.today,[year,month,day]=today.split('-').map(Number),seasonMonth=Number(this.overviewData?.energy_season_start_month||7),seasonDay=Number(this.overviewData?.energy_season_start_day||1);
    const seasonYear=month>seasonMonth||(month===seasonMonth&&day>=seasonDay)?year:year-1;
    const startYear=this.copReportMode==='yearly'?year:seasonYear,startMonth=this.copReportMode==='yearly'?1:seasonMonth,startDay=this.copReportMode==='yearly'?1:seasonDay;
    const start=`${startYear}-${String(startMonth).padStart(2,'0')}-${String(startDay).padStart(2,'0')}`;
    const previousStart=`${startYear-1}-${String(startMonth).padStart(2,'0')}-${String(startDay).padStart(2,'0')}`;
    const daysIn=(y,m)=>[31,(y%4===0&&(y%100!==0||y%400===0))?29:28,31,30,31,30,31,31,30,31,30,31][m-1];
    const previousEnd=`${year-1}-${String(month).padStart(2,'0')}-${String(Math.min(day,daysIn(year-1,month))).padStart(2,'0')}`;
    const temperatures=new Map();
    for(const interval of data.timeline?.intervals||[]){const key=String(interval.local_date||'').slice(0,7),item=interval.temperatures?.[data.source?.source_id];if(!item)continue;const t=temperatures.get(key)||{valid:0,expected:0,weighted:0,dates:new Set()};t.dates.add(interval.local_date);t.expected+=Number(item.expected_seconds)||0;if(item.mean!=null&&item.valid_seconds>0){t.valid+=Number(item.valid_seconds);t.weighted+=Number(item.mean)*Number(item.valid_seconds);}temperatures.set(key,t);}
    const byMonth=new Map((data.monthly?.rows||[]).map(r=>[r.month,r]));
    const get=(key)=>{const row=byMonth.get(key),t=temperatures.get(key),[y,m]=key.split('-').map(Number),temperatureCoverageKnown=t&&t.dates.size===daysIn(y,m)&&t.expected>0;
      const vendor=this.copReportSource==='vendor';const he=vendor?row?.vendor_heating_electricity_kwh:row?.provisional_shelly_heating_electricity_kwh,de=vendor?row?.vendor_dhw_electricity_kwh:row?.provisional_shelly_dhw_electricity_kwh;
      const heSum=he!=null&&de!=null?Number(he)+Number(de):null,ht=row?.heating_thermal_kwh,dt=row?.dhw_thermal_kwh,htSum=ht!=null&&dt!=null?Number(ht)+Number(dt):null,useControllerTotals=vendor&&(heSum==null||htSum==null)&&row?.vendor_combined_electricity_kwh!=null&&row?.vendor_combined_thermal_kwh!=null,te=useControllerTotals?row.vendor_combined_electricity_kwh:heSum,tt=useControllerTotals?row.vendor_combined_thermal_kwh:htSum;
      const eligible=row?.snapshot_status==='final'&&(vendor||row?.provisional_cop_quality==='provisional_controller_proportions'),present=v=>v!=null&&Number.isFinite(Number(v)),hvalid=eligible&&present(he)&&Number(he)>0&&present(ht),dvalid=eligible&&present(de)&&Number(de)>0&&present(dt),tvalid=eligible&&present(te)&&Number(te)>0&&present(tt);
      const valid=hvalid&&dvalid&&tvalid;
      const reason=!row?'monthly report unavailable':row.snapshot_status!=='final'?'snapshot not final':!vendor&&row.provisional_cop_quality!=='provisional_controller_proportions'?(row.provisional_cop_reasons||[]).join(', ')||'Shelly evidence incomplete':'required thermal or electricity evidence unavailable';
      return {month:key,valid,eligible,hvalid,dvalid,tvalid,reason,he,de,te,ht,dt,tt,temperature:temperatureCoverageKnown&&t.valid>0?t.weighted/t.valid:null,temperature_coverage:temperatureCoverageKnown?100*t.valid/t.expected:null,temperature_expected:temperatureCoverageKnown?t.expected:null,temperature_valid:temperatureCoverageKnown?t.valid:0,temperature_weighted:temperatureCoverageKnown?t.weighted:0};};
    const months=[];let index=startYear*12+startMonth-1,last=year*12+month-1;for(;index<=last;index++){const y=Math.floor(index/12),m=index%12+1,key=`${y}-${String(m).padStart(2,'0')}`,prior=`${y-1}-${String(m).padStart(2,'0')}`,current=get(key),previous=get(prior),full=key<today.slice(0,7)&&!(key===start.slice(0,7)&&startDay!==1);months.push({current,previous,full,paired:full&&current.valid&&previous.valid});}
    const aggregate=(items)=>{const valid=items.filter(x=>x.valid),sum=k=>valid.reduce((a,x)=>a+Number(x[k]),0),ratio=(a,b)=>valid.length&&sum(b)>0?sum(a)/sum(b):null,coverageKnown=valid.length&&valid.every(x=>x.temperature_expected!=null),observed=valid.reduce((a,x)=>a+x.temperature_valid,0),expected=coverageKnown?valid.reduce((a,x)=>a+x.temperature_expected,0):0,temp=coverageKnown&&observed>0?valid.reduce((a,x)=>a+x.temperature_weighted,0)/observed:null;return {count:valid.length,he:valid.length?sum('he'):null,de:valid.length?sum('de'):null,te:valid.length?sum('te'):null,ht:valid.length?sum('ht'):null,dt:valid.length?sum('dt'):null,tt:valid.length?sum('tt'):null,hcop:ratio('ht','he'),dcop:ratio('dt','de'),tcop:ratio('tt','te'),temperature:temp,temperature_coverage:coverageKnown&&expected>0?100*observed/expected:null};};
    return {start,today,previousStart,previousEnd,months,aggregate};
  }

  copView() {
    const controls=`<div class="monthly-controls"><fieldset><legend>Period</legend>${[['seasonal','Seasonal'],['yearly','Yearly']].map(([id,label])=>`<button type="button" class="cop-report-mode" data-value="${id}" aria-pressed="${this.copReportMode===id}">${label}</button>`).join('')}</fieldset><fieldset><legend>Data source</legend>${[['vendor','Vendor'],['shelly','Provisional Shelly']].map(([id,label])=>`<button type="button" class="cop-report-source" data-value="${id}" aria-pressed="${this.copReportSource===id}">${label}</button>`).join('')}</fieldset></div>`;
    const model=this.copSimpleModel(),number=(x,d=2)=>x==null?'N/A':n(x,d),temperature=x=>x.temperature==null?'N/A':`${number(x.temperature,1)} (${number(x.temperature_coverage,1)}% coverage${x.temperature_coverage<99.999?' · partial':''})`,cells=x=>[number(x.dcop),number(x.hcop),number(x.tcop),number(x.de),number(x.he),number(x.te),number(x.dt),number(x.ht),number(x.tt),temperature(x)];
    let report=`<p class="muted">${esc(this.copSimpleError||'Loading monthly evidence…')}</p>`;
    if(model){const toRow=x=>({...x,hcop:x.hvalid?Number(x.ht)/Number(x.he):null,dcop:x.dvalid?Number(x.dt)/Number(x.de):null,tcop:x.tvalid?Number(x.tt)/Number(x.te):null,...(!x.eligible?{he:null,de:null,te:null,ht:null,dt:null,tt:null}:{})});
      const completed=model.months.filter(x=>x.full),current=completed.map(x=>x.current),previous=completed.map(x=>x.previous),total=model.aggregate(current),paired=completed.filter(x=>x.paired),cur=model.aggregate(current),prev=model.aggregate(previous),matchedCurrent=model.aggregate(paired.map(x=>x.current)),matchedPrevious=model.aggregate(paired.map(x=>x.previous));
      const panel=(title,x)=>`<article class="card"><h3>${esc(title)}</h3><p>Available-month total · ${x.count} eligible month(s)</p><div class="mini-stats">${[['DHW COP',x.dcop],['Heating COP',x.hcop],['Total COP',x.tcop],['Electricity kWh',x.te],['Thermal kWh',x.tt]].map(([label,value])=>`<span>${esc(label)}<b>${number(value)}</b></span>`).join('')}<span>Outdoor °C<b>${temperature(x)}</b></span></div></article>`;
      const change=(key)=>matchedPrevious[key]!=null&&matchedPrevious[key]!==0?`${n(100*(matchedCurrent[key]-matchedPrevious[key])/matchedPrevious[key],1)}%`:'N/A';
      const comparison=paired.length?`Comparable ${paired.length} matched month position(s): DHW COP ${change('dcop')} · Heating COP ${change('hcop')} · Total COP ${change('tcop')} · Electricity ${change('te')} · Thermal ${change('tt')}.`:'Comparison unavailable: no matching eligible months.';
      report=`<article class="card page-card"><h2>Monthly ${this.copReportSource==='vendor'?'Vendor':'Provisional Shelly'} energy & COP</h2><p>Current ${esc(model.start)} to ${esc(model.today)}. Only final complete calendar months are included; the current partial month and partial season-boundary months remain N/A. COP uses summed thermal / electricity, never averaged COPs.</p><div class="table-wrap"><table><thead><tr>${['Month','DHW COP','Heating COP','Total COP','DHW electricity kWh','Heating electricity kWh','Total electricity kWh','DHW thermal kWh','Heating thermal kWh','Total thermal kWh','Outdoor °C'].map(x=>`<th>${esc(x)}</th>`).join('')}</tr></thead><tbody>${model.months.map(({current,full})=>{const row=toRow({...current,valid:current.valid&&full,eligible:current.eligible&&full,hvalid:current.hvalid&&full,dvalid:current.dvalid&&full,tvalid:current.tvalid&&full});return `<tr><td>${esc(row.month)}<small>${!row.valid?` · ${esc(full?row.reason:'partial period')}`:''}</small></td>${cells(row).map(v=>`<td>${v}</td>`).join('')}</tr>`;}).join('')}<tr><th>Available-month total (${total.count} months)</th>${cells(total).map(v=>`<td>${v}</td>`).join('')}</tr></tbody></table></div><p class="muted">Outdoor averages use validated elapsed seconds; partial coverage is labelled and gaps are not filled. N/A means unavailable, not zero. Provisional Shelly is not verified Primary COP.</p></article><section class="grid equipment-charts">${panel(`Current ${model.start}–${model.today}`,cur)}${panel(`Previous ${model.previousStart}–${model.previousEnd}`,prev)}</section><p class="muted">${comparison} Panel totals use independently eligible months and do not represent complete periods when months are missing.</p>`;}
    return `${controls}${report}<details class="cop-advanced" ${this.copAdvancedOpen?'open':''}><summary>Advanced Analysis</summary>${this.copAdvancedView()}</details>`;
  }

  copAdvancedView() {
    const points=this.v02Report?.ecodan_space_heating||[];
    const reports=this.v02Report?.ecodan_reports||{};const report=(label,item)=>`<span>${label}<b>${item?.cop==null?"Unavailable":n(item.cop,2)}</b><small>${n(item?.thermal_kwh,2)} kWh thermal / ${n(item?.electricity_kwh,2)} kWh electricity · ${item?.matched_interval_count||0} matched category interval(s)</small></span>`;
    const month=this.fullCalendarMonth(this.selectedPeriod);
    const monthly=month===this.selectedMonthReport?.month?this.selectedMonthReport:null;
    const provisional=month?`<h3>Vendor Monthly COP · ${esc(month)}</h3><div class="mini-stats">${[["Heating",monthly?.vendor_heating_cop],["DHW",monthly?.vendor_dhw_cop],["Combined",monthly?.vendor_combined_cop]].map(([label,value])=>`<span>${label}<b>${value==null?"Unavailable":n(value,2)}</b></span>`).join("")}</div><h3>Provisional Monthly Shelly COP · ${esc(month)}</h3><div class="mini-stats">${[["Heating",monthly?.provisional_shelly_heating_cop],["DHW",monthly?.provisional_shelly_dhw_cop],["Combined",monthly?.provisional_shelly_combined_cop]].map(([label,value])=>`<span>${label}<b>${value==null?"Unavailable":n(value,2)}</b></span>`).join("")}</div><p class="muted">Provisional monthly COP uses controller-proportion estimates: measured Shelly electricity is allocated by controller heating/DHW electricity proportions with controller thermal production divided by the resulting electricity. This is not a verified operating-mode split. ${monthly?.provisional_shelly_combined_cop==null?`Unavailable: ${esc((monthly?.provisional_cop_reasons||[]).join('; ')||'monthly evidence unavailable')}.`:''}</p>`:"";
    const year=["this_year","previous_year","current_season","previous_season"].includes(this.historyPreset)?this.selectedPeriod?.start_date?.slice(0,4):null;
    const periodRows=(this.selectedYearReport?.rows||[]).filter(row=>row.month>=String(this.selectedPeriod?.start_date||"").slice(0,7)&&row.month<=String(this.selectedPeriod?.end_date||"").slice(0,7));
    const eligible=periodRows.filter((row)=>row.snapshot_status==="final"&&row.provisional_cop_quality==="provisional_controller_proportions"&&[row.heating_thermal_kwh,row.dhw_thermal_kwh,row.vendor_heating_electricity_kwh,row.vendor_dhw_electricity_kwh,row.vendor_combined_electricity_kwh,row.provisional_shelly_heating_electricity_kwh,row.provisional_shelly_dhw_electricity_kwh,row.provisional_shelly_heating_cop,row.provisional_shelly_dhw_cop,row.provisional_shelly_combined_cop].every((value)=>value!=null&&Number.isFinite(Number(value)))&&row.vendor_heating_electricity_kwh>0&&row.vendor_dhw_electricity_kwh>0&&row.vendor_combined_electricity_kwh>0&&row.provisional_shelly_heating_electricity_kwh>0&&row.provisional_shelly_dhw_electricity_kwh>0);
    const sum=(fn)=>eligible.reduce((total,row)=>total+Number(fn(row)),0);
    const ratio=(numerator,denominator)=>eligible.length&&denominator>0?n(numerator/denominator,2):"Unavailable";
    const heat=sum((row)=>row.heating_thermal_kwh),dhw=sum((row)=>row.dhw_thermal_kwh),combined=sum((row)=>row.vendor_combined_thermal_kwh??(Number(row.heating_thermal_kwh)+Number(row.dhw_thermal_kwh)));
    const vendorHeat=sum((row)=>row.vendor_heating_electricity_kwh),vendorDhw=sum((row)=>row.vendor_dhw_electricity_kwh),vendorTotal=sum((row)=>row.vendor_combined_electricity_kwh);
    const shellyHeat=sum((row)=>row.provisional_shelly_heating_electricity_kwh),shellyDhw=sum((row)=>row.provisional_shelly_dhw_electricity_kwh);
    const names=["January","February","March","April","May","June","July","August","September","October","November","December"];
    const ordered=eligible.map((row)=>row.month).sort();const monthName=(value)=>names[Number(value.slice(5,7))-1];
    const coverage=ordered.length?`${monthName(ordered[0])}${ordered[0].slice(0,4)!==ordered.at(-1).slice(0,4)?' '+esc(ordered[0].slice(0,4)):''} to ${monthName(ordered.at(-1))} ${esc(ordered.at(-1).slice(0,4))}, ${ordered.length} eligible month${ordered.length===1?"":"s"} · included: ${ordered.map(esc).join(", ")}`:"No eligible months";
    const excluded=periodRows.filter(row=>!eligible.includes(row)).map(row=>`${esc(row.month)}: ${esc((row.provisional_cop_reasons||[]).join(', ')|| (row.snapshot_status!=='final'?'snapshot not final':'required matched monthly inputs unavailable'))}`).join('; ');
    const annual=year?`<h3>${this.historyPreset.includes('season')?'Energy season':'Annual'} Vendor COP — COP for available months</h3><p class="muted">${coverage} · selected ${esc(this.selectedPeriod?.start_date)} to ${esc(this.selectedPeriod?.end_date)} · excluded: ${excluded||'none reported'}</p><div class="mini-stats"><span>Heating<b>${ratio(heat,vendorHeat)}</b></span><span>DHW<b>${ratio(dhw,vendorDhw)}</b></span><span>Combined<b>${ratio(combined,vendorTotal)}</b></span></div><h3>${this.historyPreset.includes('season')?'Energy season':'Annual'} Provisional Shelly COP — COP for available months</h3><div class="mini-stats"><span>Heating<b>${ratio(heat,shellyHeat)}</b></span><span>DHW<b>${ratio(dhw,shellyDhw)}</b></span><span>Combined<b>${ratio(combined,shellyHeat+shellyDhw)}</b></span></div><p class="muted">Both comparisons use the same eligible months and ratios of total thermal energy to total electricity. Shelly categories are controller-proportion estimates.</p>`:"";
    const heatPumps=this.equipment.filter((item)=>item.kind==="heat_pump");const edit=this.thermalEdit||{};
    const ledger=this.thermalLedger?.readings||[];const rows=ledger.map((row)=>`<tr><td>${esc(row.local_date)} ${esc(row.local_time)} ${esc(row.timezone)} fold ${row.fold}</td><td>${esc(row.ecodan_equipment_id)}</td><td>${n(row.heating_thermal_kwh,3)}</td><td>${n(row.dhw_thermal_kwh,3)}</td><td>${esc(row.source_label)}</td><td><button class="thermal-edit" data-id="${row.id}">Edit</button> <button class="thermal-delete" data-id="${row.id}">Delete</button></td></tr>`).join("");
    const form=this.thermalLedger?`<form class="thermal-form"><input type="hidden" name="reading_id" value="${esc(edit.id||"")}"><label>Heat pump <select name="ecodan_equipment_id">${heatPumps.map((item)=>`<option value="${esc(item.equipment_id)}" ${edit.ecodan_equipment_id===item.equipment_id?"selected":""}>${esc(item.display_name)}</option>`).join("")}</select></label><label>Local date <input required type="date" name="local_date" value="${esc(edit.local_date||"")}"></label><label>Local time <input required type="time" step="1" name="local_time" value="${esc(edit.local_time||"")}"></label><label>DST occurrence <select name="fold"><option value="">Unambiguous</option><option value="0" ${edit.fold===0?"selected":""}>First</option><option value="1" ${edit.fold===1?"selected":""}>Second</option></select></label><label>Cumulative heating thermal <input type="number" min="0" step="any" name="heating_thermal_kwh" value="${esc(edit.heating_thermal_kwh??"")}"></label><label>Cumulative DHW thermal <input type="number" min="0" step="any" name="dhw_thermal_kwh" value="${esc(edit.dhw_thermal_kwh??"")}"></label><label>Vendor heating electricity (optional) <input type="number" min="0" step="any" name="vendor_heating_electricity_kwh" value="${esc(edit.vendor_heating_electricity_kwh??"")}"></label><label>Vendor DHW electricity (optional) <input type="number" min="0" step="any" name="vendor_dhw_electricity_kwh" value="${esc(edit.vendor_dhw_electricity_kwh??"")}"></label><label>Meter identity <input required name="meter_identity" value="${esc(edit.meter_identity||"")}"></label><label>Source label <input required name="source_label" value="${esc(edit.source_label||"")}"></label><label>Unit <select name="unit"><option>kWh</option><option>Wh</option><option>MWh</option></select></label><label>Note <input name="note" value="${esc(edit.note||"")}"></label><button class="primary" type="submit">${edit.id?"Save revision":"Add cumulative reading"}</button></form><div class="table-wrap"><table><thead><tr><th>Effective time</th><th>Equipment</th><th>Heat kWh</th><th>DHW kWh</th><th>Source</th><th>Actions</th></tr></thead><tbody>${rows||'<tr><td colspan="6">First reading establishes the baseline.</td></tr>'}</tbody></table></div>`:'<p class="muted">Administrator access is required to manage cumulative readings.</p>';
    return `${this.periodControls()}<article class="card"><h2>Ecodan-only COP reports</h2><div class="mini-stats">${report("Space heating COP",reports.heating)}${report("DHW COP",reports.dhw)}${report("Combined COP",reports.combined)}</div><p class="muted">Combined COP is the ratio of measured thermal sums to exactly matched electricity sums. COP values are never averaged. AC electricity and thermal estimates are excluded.</p>${provisional}${annual}</article><p class="muted">Performance curves require outdoor temperature and electricity and generated heat measured over matching intervals; monthly estimates do not create curve points.</p><section class="grid equipment-charts"><article class="card"><h2>Ecodan Space-Heating Performance Curve</h2>${this.responseCurve(points,{kind:"heating",thermal:true})}</article><article class="card"><h2>Ecodan DHW Performance Curve</h2>${this.responseCurve(this.v02Report?.ecodan_dhw||[],{kind:"dhw",thermal:true})}</article></section><section class="grid equipment-charts"><article class="card"><h2>Monthly provisional heating COP vs outdoor temperature</h2>${this.monthlyCopTemperatureChart("heating",year?periodRows:(monthly?[monthly]:[]))}</article><article class="card"><h2>Monthly provisional DHW COP vs outdoor temperature</h2>${this.monthlyCopTemperatureChart("dhw",year?periodRows:(monthly?[monthly]:[]))}</article></section><article class="card page-card"><h2>Measured cumulative Ecodan generation readings</h2><p class="muted">Enter cumulative meter observations only. The first is a baseline. Negative differences are resets/corrections; no value is clamped. Multi-day spans remain clearly labelled interval COP.</p>${this.thermalLedger?`<p><button type="button" class="primary thermal-backfill">Backfill configured thermal counters for selected period</button></p>`:""}${form}</article>${this.monthlyView()}${this.temperatureCopAnalysis()}`;
  }

  recentTable(records = this.history.slice(0, 7)) {
    if (!records.length) return `<div class="empty">No daily records yet. The first close runs at 05:00 local time.</div>`;
    return `<div class="table-wrap"><table><thead><tr><th>Date</th><th>Whole house</th><th>HP confirmed</th><th>HP assumed</th><th>HP estimated heating</th><th>Estimated DHW</th><th>AC confirmed</th><th>AC selected/estimated</th><th>Operational heating (includes assumed)</th><th>Canonical heating</th><th>DHW</th><th>Heating + DHW</th><th>Cooling</th><th>HVAC idle</th><th>Other HVAC</th><th>Other household</th><th>Unclassified HVAC electricity</th><th>Discrepancy (signed)</th><th>PV</th><th>Import</th><th>Export</th><th>Net grid balance</th><th>Self-sufficiency</th><th>Quality</th></tr></thead><tbody>
      ${records.map((r) => `<tr><td>${esc(r.local_date)}</td><td>${n(r.energy?.household_kwh)} kWh</td>
        <td>${n(r.energy?.confirmed_heat_pump_heating_kwh)} kWh</td><td>${n(r.energy?.assumed_heat_pump_heating_kwh)} kWh</td><td>${n(r.energy?.estimated_heat_pump_heating_kwh)} kWh · provisional</td><td>${n(r.energy?.estimated_dhw_kwh)} kWh · provisional</td>
        <td>${n(r.energy?.confirmed_ac_heating_kwh)} kWh</td><td>${n(addNullable(r.energy?.selected_ac_heating_kwh,r.energy?.estimated_ac_heating_kwh))} kWh</td>
        <td>${this.evidence(r.energy?.operational_space_heating_kwh,r.energy?.known_operational_space_heating_kwh)}</td><td>${n(r.energy?.space_heating_kwh)} kWh</td><td>${this.evidence(r.energy?.dhw_kwh,r.energy?.known_operational_dhw_kwh??r.energy?.known_dhw_kwh)}</td><td>${this.evidence(r.energy?.heating_and_dhw_kwh,addNullable(r.energy?.known_operational_space_heating_kwh??r.energy?.known_space_heating_kwh,r.energy?.known_operational_dhw_kwh??r.energy?.known_dhw_kwh))}</td><td>${this.evidence(r.energy?.cooling_kwh,r.energy?.known_cooling_kwh)}</td>
        <td>${this.evidence(r.energy?.idle_kwh,r.energy?.known_idle_kwh)}</td><td>${this.evidence(r.energy?.other_hvac_kwh,r.energy?.known_other_hvac_kwh)}</td><td>${n(r.energy?.other_household_kwh)} kWh</td><td>${n(r.energy?.unknown_kwh)} kWh</td><td>${n(r.energy?.unallocated_discrepancy_kwh)} kWh</td>
        <td>${this.siteEvidence(r,"pv_kwh")}</td><td>${this.siteEvidence(r,"import_kwh")}</td><td>${this.siteEvidence(r,"export_kwh")}</td><td>${r.energy?.net_grid_balance_kwh==null?"Unavailable":`${n(r.energy.net_grid_balance_kwh)} kWh · ${esc((r.energy.net_grid_balance_quality||"unavailable").replaceAll("_"," "))}`}</td><td>${n(r.energy?.self_sufficiency_percent)}%</td><td>${this.quality(r)}</td></tr>`).join("")}
    </tbody></table></div>`;
  }

  overview() {
    const selected = this.selectedRecord();
    const isToday = this.historyPreset === "today";
    const comparison = isToday ? this.overviewData?.yesterday_same_cutoff?.energy : null;
    const full = isToday ? this.overviewData?.yesterday_full?.energy : null;
    const hourlyCoverage=this.overviewData?.today_interval_coverage;
    const yesterdayCoverage=this.overviewData?.yesterday_interval_coverage;
    const comparableIntervals=hourlyCoverage?.complete===true&&yesterdayCoverage?.complete===true&&Number.isFinite(hourlyCoverage.expected_seconds)&&hourlyCoverage.expected_seconds===yesterdayCoverage.expected_seconds;
    const status = isToday ? (this.overviewData?.stale ? `Partial/stale — ${this.refreshError || "hourly coverage incomplete"}` : "Actual through latest completed hour") : (selected?.provisional&&selected?.finalized===false?"Provisional completed day — authoritative daily close pending":"Validated selected-period summary");
    const metric = (label, object) => label === "Whole-House Electricity" ? object?.household_kwh : label === "Heating Electricity" ? object?.space_heating_kwh : label === "DHW Electricity" ? object?.dhw_kwh : label === "Heating + DHW" ? object?.heating_and_dhw_kwh : label === "Cooling Electricity" ? object?.cooling_kwh : label === "PV Generation" ? object?.pv_kwh : object?.self_sufficiency_percent;
    const knownMetric = (label, object) => label === "Heating Electricity" ? (object?.known_operational_space_heating_kwh ?? object?.known_space_heating_kwh) : label === "DHW Electricity" ? (object?.known_operational_dhw_kwh ?? object?.known_dhw_kwh) : label === "Heating + DHW" && Number.isFinite(object?.known_operational_space_heating_kwh ?? object?.known_space_heating_kwh) && Number.isFinite(object?.known_operational_dhw_kwh ?? object?.known_dhw_kwh) ? (object.known_operational_space_heating_kwh ?? object.known_space_heating_kwh) + (object.known_operational_dhw_kwh ?? object.known_dhw_kwh) : label === "Cooling Electricity" ? object?.known_cooling_kwh : null;
    return `${this.periodControls()}<div class="toolbar"><div><b>${esc(this.selectedPeriod?.label || "Today")} <span class="quality ${this.historyCoverage?.complete?"good":"partial"}">${this.historyCoverage?.complete?"Complete":"Partial"}</span></b><span>${esc(status)}${isToday?` · ${n(hourlyCoverage?.coverage_percent,0)}% hourly coverage · cutoff ${esc(this.overviewData?.cutoff_local || "—")} (${esc(this.overviewData?.timezone || "HA timezone")})`:""} · updated ${esc(selected?.updated_at || "—")}</span>${isToday&&hourlyCoverage?.missing_intervals?.length?`<span class="warning">Missing: ${hourlyCoverage.missing_intervals.map((item)=>esc(item.start)).join(", ")}</span>`:""}</div><button class="refresh">Refresh now</button></div>
    <section class="kpis">${this.kpis().map(([icon, label, value, color, unit = "kWh", known]) => {const shown=value??known;return `
      <article class="card kpi"><div class="kpi-icon ${color}"><ha-icon icon="${icon}"></ha-icon></div>
      <div><span>${label}</span><strong>${shown==null?"Unavailable":`${n(shown)} ${unit}`}</strong>
      ${value==null&&known!=null?`<small>${label==="Heating + DHW"?"<b>Partial known subtotal. Complete total unavailable.</b>":"<b>Partial known subtotal</b> · complete total unavailable"}</small>`:shown==null?`<small>Missing or incomplete source evidence</small>`:""}${isToday&&shown!=null&&(selected?.energy?.provisional||value==null)?`<small><b>Known/provisional through cutoff</b> · ${esc(this.overviewData?.cutoff_local || "latest completed hour")} ${esc(this.overviewData?.timezone || "")}</small>`:""}<small>${isToday?this.comparisonText(value, metric(label, comparison), metric(label, full), unit, knownMetric(label, comparison), comparableIntervals): `Selected period · ${esc(this.selectedPeriod?.start_date || "—")}–${esc(this.selectedPeriod?.end_date || "—")}`}</small></div></article>`;}).join("")}</section>
    <section class="grid top-grid">
      <article class="card wide"><h2><ha-icon icon="mdi:home-thermometer-outline"></ha-icon>Heating Energy vs Outdoor Temperature</h2>${this.scatterChart()}${this.recoveredHeatingChart()}</article>
      <article class="card"><h2><ha-icon icon="mdi:chart-box-outline"></ha-icon>Daily Energy Split</h2>${this.splitChart()}</article>
      <article class="card status-card"><h2><ha-icon icon="mdi:gauge"></ha-icon>Ecodan COP & Efficiency</h2><div class="upcoming"><ha-icon icon="mdi:chart-scatter-plot"></ha-icon><b>${this.v02Report?.ecodan_space_heating?.some((point)=>point.heating_cop!=null)?"Measured interval evidence available":"Awaiting matched thermal evidence"}</b><span>Only Ecodan measured thermal energy and exactly matched electricity are used. AC COP is never inferred.</span></div></article>
    </section>
    <section class="grid bottom-grid">
      ${this.temperatureCard("indoor")}${this.temperatureCard("outdoor")}
      <article class="card"><h2><ha-icon icon="mdi:solar-power"></ha-icon>Solar PV and grid</h2>${this.pvPeriodMetrics(selected)}${this.recoveredSiteEvidence()}</article>
      <article class="card wide"><h2><ha-icon icon="mdi:clock-outline"></ha-icon>Recent History</h2>${this.recentTable(this.history.slice(0, 5))}</article>
    </section><section class="grid overview-series"><article class="card"><h2>PV / grid daily electricity</h2>${this.overviewSeries("pv")}</article><article class="card"><h2>Heating electricity by equipment</h2>${this.overviewSeries("heating")}</article></section><section class="card page-card"><h2>Equipment breakdown</h2>${this.equipmentBreakdown()}</section>`;
  }

  pvPeriodMetrics(record) {
    const energy=record?.energy||{},value=(key,known)=>this.evidence(energy[key],record?.[known]);
    const net=energy.net_grid_balance_kwh,netQuality=energy.net_grid_balance_quality||"unavailable";
    const missing=this.historyCoverage?.missing_dates||[];
    const fields=this.historyCoverage?.meter_coverage?.fields||{};
    const coverage=[["PV","pv_kwh"],["Import","import_kwh"],["Export","export_kwh"],["Household","household_kwh"]].map(([label,key])=>{const f=fields[key];if(!f)return `<li>${label}: coverage unavailable</li>`;return `<li>${label}: ${f.complete?"Complete":"Partial"} · ${n(f.coverage_percent,1)}% · ${f.available_days} days · missing records: ${esc((f.missing_record_dates||[]).join(", ")||"none")} · missing measurements: ${esc((f.missing_measurement_dates||[]).join(", ")||"none")} · invalid or unreliable: ${esc((f.invalid_measurement_dates||[]).join(", ")||"none")}</li>`;}).join("");
    return `<div class="mini-stats pv-metrics"><span>PV generation <b>${value("pv_kwh","known_pv_kwh")}</b></span><span>Grid import <b>${value("import_kwh","known_import_kwh")}</b></span><span>Grid export <b>${value("export_kwh","known_export_kwh")}</b></span><span>Net grid balance <b>${net==null?"Unavailable":n(net)+" kWh"}</b><small>${esc(netQuality.replaceAll("_"," "))}${energy.net_grid_balance_cutoff_utc?` · ${esc(energy.net_grid_balance_cutoff_utc)}`:""}</small></span><span>On-site PV use <b>${energy.pv_consumed_on_site_kwh==null?"Unavailable":n(energy.pv_consumed_on_site_kwh)+" kWh"}</b></span><span>Self-consumption <b>${energy.pv_self_consumption_percent==null?"Unavailable":n(energy.pv_self_consumption_percent)+"%"}</b></span><span>Self-sufficiency <b>${energy.self_sufficiency_percent==null?"Unavailable":n(energy.self_sufficiency_percent)+"%"}</b></span></div><p class="muted">Net grid balance = export − import; negative means net consumption and positive means surplus. Ratios require complete matching inputs. Partial values use stored supported evidence.${missing.length?` Missing dates (${missing.length}): ${missing.map(esc).join(", ")}.`:""}</p><details><summary>Meter coverage and missing evidence</summary><ul>${coverage}</ul><p>Counter source quality can limit availability; missing evidence is not zero.</p></details>`;
  }

  recoveredSiteEvidence() {
    const rows=(this.monthlyReport?.rows||[]).filter(row=>["pv","import","export"].some(key=>row[`recovered_${key}_kwh`]!=null||row[`recovered_reference_${key}_kwh`]!=null));
    if(!rows.length)return "";
    return `<section><h3>Recovered historical PV and grid evidence</h3><p>Monthly provisional and overlapping reference subtotals have unverified historical mappings and are separate from the selected period above. References are non-additive; matching intervals are required for net grid and self-consumption.</p>${rows.map(row=>`<section><strong>${esc(row.month)}</strong>${["pv","import","export"].map(key=>[false,true].map(ref=>{const metric=`recovered_${ref?"reference_":""}${key}_kwh`,value=row[metric];return value==null?"":`<p>${esc(key)} · ${ref?"overlapping reference, non-additive":"provisional partial"}: ${n(value,3)} kWh · ${esc(recoveryCoverage(row.recovered_metric_evidence?.[metric]||[]))}</p>`;}).join("")).join("")}</section>`).join("")}</section>`;
  }

  overviewSeries(kind) {
    const records=kind==="pv"?[...this.history].reverse():(this.v02Report?.whole_house_heating||[]);
    const meter=(r,key)=>{const alias={pv_kwh:"pv",import_kwh:"import",export_kwh:"export"}[key],source=r.provenance?.counter_collection?.[`site.${alias}`],quality=r.meter_quality?.[key],raw=r.energy?.[key],known=r[`known_${key}`];if(["recorder_states_unreliable","unavailable","invalid","unreconciled"].includes(source)||["missing","poor","invalid","unreconciled"].includes(quality))return null;const recovered=this.siteRecovery(r,key);const v=raw??known??(recovered?.status==="provisional_partial"?recovered.value_kwh:null);if(v==null||!Number.isFinite(Number(v))||Number(v)<0)return null;const field=r.period_coverage?.meter_coverage?.fields?.[key];const complete=raw!=null&&r.partial!==true&&r.finalized!==false&&r.provisional!==true&&field?.complete!==false;return {value:Number(v),complete,detail:raw==null&&known==null&&recovered?.status==="provisional_partial"?`provisional partial · ${this.siteRecoveryDetail(recovered)}`:`${complete?"complete":"partial known evidence"} · ${quality||"field quality not recorded"} · ${source||"source not recorded"}`};};
    const heating=(r,key)=>{const devices=r[key]||[],known=devices.filter(x=>x.electricity_kwh!=null&&Number.isFinite(Number(x.electricity_kwh)));if(!known.length)return null;const estimated=known.some(x=>Number(x.assumed_kwh||0)>0||Number(x.selected_kwh||0)>0||Number(x.estimated_kwh||0)>0||["filtered","uncertain","estimated"].includes(x.quality));const classified=known.length===devices.length&&known.every(x=>(x.heating_evidence_complete??x.classification_complete)===true&&!['partial','missing','poor','unreconciled'].includes(x.quality));const throughCutoff=classified&&r.complete_through_cutoff===true;const complete=throughCutoff&&r.calendar_period_finalized===true&&!estimated;const status=!classified||!throughCutoff?"partial known subtotal":r.calendar_period_finalized!==true?"provisional through cutoff":estimated?"estimated or assumed heating":"complete finalized day";return {value:known.reduce((a,x)=>a+Number(x.electricity_kwh),0),complete,detail:`${status}${estimated?" · estimated or assumed heating":""}${r.cutoff_utc?` · cutoff ${r.cutoff_utc}`:""} · ${known.map(x=>`${x.display_name||x.equipment_id||"equipment"}: ${x.quality||"unknown quality"}`).join(", ")}`};};
    const series=kind==="pv"?[["PV",r=>meter(r,"pv_kwh")],["Household",r=>meter(r,"household_kwh")],["Import",r=>meter(r,"import_kwh")],["Export",r=>meter(r,"export_kwh")],["Net grid balance",r=>{const e=r.energy||{},value=e.net_grid_balance_kwh,state=e.net_grid_balance_quality;if(value==null||!Number.isFinite(Number(value))||!['complete','provisional_through_cutoff','partial_matched_subtotal'].includes(state))return null;return {value:Number(value),complete:state==='complete',detail:`${state.replaceAll('_',' ')} · export minus import${e.net_grid_balance_cutoff_utc?` · cutoff ${e.net_grid_balance_cutoff_utc}`:''}`};}]]:[["Heat pump heating",r=>heating(r,"heat_pumps")],["AC heating",r=>heating(r,"air_conditioners")]];
    const missing=records.flatMap(r=>{const absent=series.filter(([,get])=>get(r)==null).map(([name])=>name);return absent.length?[{date:r.local_date,absent}]:[];});
    const gapDetails=missing.length?`<details><summary>${missing.length} loaded date(s) have unavailable series</summary><p>Missing includes absent or rejected field evidence; inspect source quality for the exact cause. Dates without a stored record are not plotted.</p><ul>${missing.map(r=>`<li>${esc(r.date)} · ${esc(r.absent.join(", "))}</li>`).join("")}</ul></details>`:"";
    const values=records.flatMap(r=>series.map(([,get])=>get(r)?.value).filter(v=>v!=null&&Number.isFinite(Number(v))));
    if(!values.length)return `<div class="empty">No evidenced daily values in the loaded period.</div>${gapDetails}`;
    const min=Math.min(0,...values),max=Math.max(0,...values),span=Math.max(1,max-min),width=Math.max(360,records.length*28+55),step=(width-55)/Math.max(1,records.length),y=v=>12+(max-v)/span*125;
    return `<div class="series-scroll"><svg viewBox="0 0 ${width} 170" style="width:${width}px;height:170px" role="img" aria-label="${kind==="pv"?"PV and grid":"Heating split"} daily electricity"><line x1="40" x2="${width-10}" y1="${y(0)}" y2="${y(0)}" stroke="currentColor"/><text x="1" y="18">${n(max,1)}</text><text x="1" y="140">${n(min,1)}</text>${records.map((r,i)=>series.map(([name,get],j)=>{const evidence=get(r);if(!evidence)return "";const v=evidence.value,z=y(0),p=y(v),bw=Math.max(2,(step-3)/series.length);return `<rect x="${40+i*step+j*bw}" y="${Math.min(z,p)}" width="${Math.max(1,bw-1)}" height="${Math.max(1,Math.abs(z-p))}" fill="${["#ef4444","#238ee8","#159b5b","#f59e0b","#8b5cf6"][j]}" opacity="${evidence.complete?1:.55}"><title>${esc(r.local_date)} · ${esc(name)} ${n(v,2)} kWh · ${esc(evidence.detail)}</title></rect>`;}).join("")+((i===0||i===records.length-1||i%Math.max(1,Math.ceil(records.length/6))===0)?`<text x="${40+i*step}" y="160">${esc(String(r.local_date||"").slice(5))}</text>`:"")).join("")}</svg></div><div class="legend">${series.map(([name],i)=>`<span><i class="dot" style="display:inline-block;background:${["#ef4444","#238ee8","#159b5b","#f59e0b","#8b5cf6"][i]}"></i>${esc(name)}</span>`).join("")}</div><p class="muted">${kind==="pv"&&this.historyTotal>records.length?`Showing ${records.length} loaded dates of ${this.historyTotal}; other dates are on History pages, not necessarily missing. `:""}Faded bars indicate provisional through cutoff, partial or estimated evidence. Missing values are gaps; dates without records have no chart position.</p>${gapDetails}`;
  }

  equipmentBreakdown() {
    const rows = this.selectedRecord()?.energy?.equipment || [];
    if (!rows.length) return `<div class="empty">No enabled equipment data for this period.</div>`;
    return `<div class="table-wrap"><table><thead><tr><th>Equipment</th><th>Meter</th><th>Confirmed heating</th><th>Assumed/selected/estimated</th><th>DHW</th><th>Estimated heating</th><th>Estimated DHW</th><th>Cooling confirmed</th><th>Cooling selected</th><th>Cooling estimated</th><th>Idle</th><th>Other HVAC</th><th>Unknown / residual</th><th>Coverage</th><th>Evidence</th><th>Quality</th></tr></thead><tbody>${rows.map((r) => `<tr><td>${esc(r.display_name)}</td><td>${this.evidence(r.meter_kwh,null)}</td><td>${this.evidence(r.confirmed_heating_kwh,r.known_confirmed_heating_kwh)}</td><td>${this.evidence(addNullable(r.assumed_heating_kwh,r.selected_heating_kwh,r.estimated_heating_kwh),addNullable(r.known_assumed_heating_kwh,r.known_selected_heating_kwh,r.known_estimated_heating_kwh))}</td><td>${this.evidence(r.dhw_kwh,r.known_dhw_kwh)}</td><td>${n(r.known_estimated_hp_heating_kwh)} kWh · provisional</td><td>${n(r.known_estimated_dhw_kwh)} kWh · provisional</td><td>${this.evidence(r.confirmed_cooling_kwh,r.known_confirmed_cooling_kwh)}</td><td>${this.evidence(r.selected_cooling_kwh,r.known_selected_cooling_kwh)}</td><td>${this.evidence(r.estimated_cooling_kwh,r.known_estimated_cooling_kwh)}</td><td>${this.evidence(r.idle_kwh,r.known_idle_kwh)}</td><td>${this.evidence(r.other_hvac_kwh,r.known_other_hvac_kwh)}</td><td>${n(r.unknown_kwh)} / ${n(r.residual_kwh)} kWh</td><td>${r.coverage_percent==null?"Unknown":n(r.coverage_percent,0)+"%"}</td><td>${esc(r.classification_source||r.source||"Unavailable")}</td><td>${this.quality(r)}</td></tr>`).join("")}</tbody></table></div><div class="equipment-charts"><article><h3>Heating by equipment</h3>${this.equipmentComparison("heating")}</article><article><h3>Cooling by equipment</h3>${this.equipmentComparison("cooling")}</article></div>`;
  }

  equipmentComparison(category) {
    const rows=this.selectedRecord()?.energy?.equipment || [];
    const available=rows.filter((row)=>row.available&&row.classification_complete);
    const incomplete=rows.filter((row)=>row.available&&!row.classification_complete);
    const values=available.map((row)=>category==="heating"?(row.confirmed_heating_kwh||0)+(row.assumed_heating_kwh||0)+(row.selected_heating_kwh||0)+(row.estimated_heating_kwh||0):(row.cooling_kwh||0));
    const max=Math.max(0,...values);
    if(!available.length||max===0)return `<p class="muted">No complete validated ${category} allocation.${incomplete.length?" Partial device meters remain in the evidence table and are not rendered as zero.":""}${rows.some((row)=>!row.available)?" Some equipment is unavailable.":""}</p>`;
    return `<div class="device-bars">${available.map((row,index)=>`<div><span>${esc(row.display_name)} ${this.quality(row)}</span><i><b class="${category==='heating'?'heat':'cool'}" style="width:${100*values[index]/max}%" title="${n(values[index])} kWh · ${esc(row.quality)}"></b></i><strong>${n(values[index])} kWh</strong></div>`).join("")}</div>${incomplete.length?`<p class="warning">Partial classification excluded from bars: ${incomplete.map((row)=>esc(row.display_name)).join(", ")}. Meter and unknown energy remain in the table.</p>`:""}${rows.some((row)=>!row.available)?'<p class="warning">Unavailable equipment is excluded; total remains partial.</p>':""}`;
  }

  temperatureCard(role) {
    const source = this.representativeSource(role);
    const label = role === "indoor" ? "Indoor" : "Outdoor";
    if (!source) return `<article class="card temperature-card"><h2><ha-icon icon="${role === "indoor" ? "mdi:home-thermometer" : "mdi:thermometer-lines"}"></ha-icon>Representative ${label} Temperature</h2><div class="not-configured">Not configured</div><p class="muted">Select one ${role === "indoor" ? "indoor location" : "measured outdoor-air sensor"} in Settings → Devices & services → Home Energy Intelligence → Configure. No coverage percentage is inferred.</p></article>`;
    const today = source ? this.selectedRecord()?.temperatures?.[source.source_id] : null;
    const yesterday = source ? this.overviewData?.yesterday_full?.temperatures?.[source.source_id] : null;
    const diagnostic=(this.overviewData?.temperature_pipeline||[]).find((item)=>item.source_id===source.source_id)||{};
    const explanation = role === "indoor" ? "Selected location; not a whole-house mean." : "Selected measured source; not weather-provider data.";
    const displayedTemperature=this.historyPreset==="today" ? today?.latest_value : today?.mean;
    return `<article class="card temperature-card"><h2><ha-icon icon="${role === "indoor" ? "mdi:home-thermometer" : "mdi:thermometer-lines"}"></ha-icon>Representative ${label} Temperature</h2>
      <div class="temperature">${displayedTemperature==null?"Unavailable":`${n(displayedTemperature)} °C`}</div>
      <p class="muted">Source: ${esc(source.entity_id || source.source_id)} · latest valid: ${esc(today?.latest_timestamp || "unavailable")} · ${esc(explanation)}</p>
      <div class="mini-stats"><span>Period mean <b>${n(today?.mean)} °C</b></span>${this.historyPreset==="today"?`<span>Yesterday mean <b>${n(yesterday?.mean)} °C</b></span>`:""}<span>Min / max <b>${n(today?.minimum)} / ${n(today?.maximum)} °C</b></span><span>Coverage <b>${today?.coverage_percent==null?"Unavailable":n(today.coverage_percent,0)+"%"}</b></span><span>Quality <b>${esc(today ? this.temperatureQualityLabel(today) : (diagnostic.pipeline_stage || "missing"))}</b></span></div>${today?.mean==null?`<p class="warning">Pipeline: ${esc(diagnostic.pipeline_stage||"not yet diagnosed").replaceAll("_"," ")} · live ${esc(diagnostic.live_state??"unavailable")} ${esc(diagnostic.live_unit||"")} · last update ${esc(diagnostic.live_last_updated||"unavailable")} · persisted hourly summaries ${n(diagnostic.persisted_hourly_summaries,0)}</p>`:""}${this.temperatureTimeline(role)}</article>`;
  }

  comparisonText(today, same, full, unit, knownSame = null, comparableIntervals = true) {
    if (same == null && Number.isFinite(knownSame)) return `Yesterday same cutoff ${n(knownSame)} ${unit} · partial known subtotal; comparison unavailable · full ${n(full)} ${full == null ? "" : unit}`;
    if (today == null && Number.isFinite(same)) return `Yesterday same cutoff ${n(same)} ${unit} · comparison unavailable (today partial) · full ${n(full)} ${full == null ? "" : unit}`;
    if (today == null || same == null) return `Yesterday same cutoff unavailable · full ${n(full)} ${full == null ? "" : unit}`;
    if (!comparableIntervals) return `Yesterday same cutoff ${n(same)} ${unit} · comparison unavailable (interval coverage or duration differs) · full ${n(full)} ${full == null ? "" : unit}`;
    const difference = today-same; const percent = same>0 ? 100*difference/same : null;
    return `Yesterday same cutoff ${n(same)} ${unit} · Δ ${difference>=0?"+":""}${n(difference)} ${unit}${percent==null?"":` (${percent>=0?"+":""}${n(percent)}%)`} · full ${n(full)} ${full==null?"":unit}`;
  }

  temperatureTimeline(role = null) {
    const source = role ? this.representativeSource(role) : null;
    if (role && !source) return `<div class="empty">No representative source configured.</div>`;
    const timeline = this.temperatureTimelineData;
    if (this.temperatureTimelineError) return `<div class="empty">Temperature timeline unavailable: ${esc(this.temperatureTimelineError)}</div>`;
    if (!timeline) return `<div class="empty">Temperature timeline has not loaded.</div>`;
    const sourceIds = role ? [source.source_id] : timeline.source_ids;
    const sourceById = Object.fromEntries((timeline.sources || []).map((item) => [item.source_id, item]));
    const values = timeline.intervals.flatMap((row) => sourceIds.flatMap((sourceId) => {
      const item = row.temperatures?.[sourceId];
      return [item?.minimum, item?.mean, item?.maximum]
        .filter((value) => value != null && Number.isFinite(Number(value))).map(Number);
    }));
    if (!values.length) {
      const daily = role ? this.selectedRecord()?.temperatures?.[source.source_id] : null;
      const explanation = timeline.resolution === "hourly" && daily?.mean != null
        ? "Daily summary available, but hourly temperature history has not been archived/backfilled. Use Settings diagnostics and bounded temperature-only backfill after verifying historical mappings."
        : "No validated temperature measurements are archived for this period.";
      return `<div class="empty">${esc(explanation)}</div>`;
    }
    const measuredLow = Math.min(...values), measuredHigh = Math.max(...values);
    const measuredSpan = measuredHigh-measuredLow;
    const domainPadding = measuredSpan > 0 ? Math.max(.5, measuredSpan*.08) : 1;
    const low = measuredLow-domainPadding, high = measuredHigh+domainPadding;
    const span = high-low;
    const chartWidth=320,chartHeight=190,plotLeft=48,plotRight=308,plotTop=12,plotBottom=148;
    const dataLeft=plotLeft+8,dataRight=plotRight-8;
    const rangeStart = Date.parse(timeline.range_start_utc), rangeEnd = Date.parse(timeline.range_end_utc);
    const clamp=(value,minimum,maximum)=>Math.max(minimum,Math.min(maximum,value));
    const xFor = (timestamp) => clamp(dataLeft+(dataRight-dataLeft)*(Date.parse(timestamp)-rangeStart)/Math.max(1,rangeEnd-rangeStart),dataLeft,dataRight);
    const yFor = (value) => clamp(plotBottom-(Number(value)-low)*(plotBottom-plotTop)/span,plotTop,plotBottom);
    const yAxis=this.axisTicks(low,high).map((value)=>`<g><line x1="${plotLeft}" x2="${plotRight}" y1="${yFor(value)}" y2="${yFor(value)}" class="temp-grid"></line><text x="${plotLeft-6}" y="${yFor(value)+3}" text-anchor="end">${n(value,1)} °C</text></g>`).join("");
    const rendered = sourceIds.map((sourceId, sourceIndex) => {
      const segments=[]; let points=[];
      timeline.intervals.forEach((row) => {
        const item=row.temperatures?.[sourceId];
        if(item?.mean==null||!Number.isFinite(Number(item.mean))){if(points.length){segments.push(points);points=[];}return;}
        points.push(`${xFor(row.start_utc)},${yFor(item.mean)}`);
      });
      if(points.length)segments.push(points);
      const sourceInfo=sourceById[sourceId]||{};
      const markers=timeline.intervals.map((row) => {
        const item=row.temperatures?.[sourceId];if(item?.mean==null||!Number.isFinite(Number(item.mean)))return "";
        const x=xFor(row.start_utc),y=yFor(item.mean);
        const detail=`${row.local_label} ${timeline.timezone} · ${n(item.mean)} °C · min ${n(item.minimum)} · max ${n(item.maximum)} · coverage ${n(item.coverage_percent,1)}% (${n(item.valid_seconds,0)}/${n(item.expected_seconds,0)} s) · ${this.temperatureQualityLabel(item)} · ${sourceInfo.display_name||sourceId} · ${sourceInfo.entity_id||sourceId}`;
        const range=item.minimum!=null&&item.maximum!=null&&Number.isFinite(Number(item.minimum))&&Number.isFinite(Number(item.maximum))?`<line class="temp-range t${sourceIndex%4}" x1="${x}" x2="${x}" y1="${yFor(item.minimum)}" y2="${yFor(item.maximum)}"></line>`:"";
        return `${range}<g tabindex="0" role="button" aria-label="${esc(detail)}"><circle class="temp-hit" cx="${x}" cy="${y}" r="8"></circle><circle class="temp-point t${sourceIndex%4}" cx="${x}" cy="${y}" r="3"><title>${esc(detail)}</title></circle></g>`;
      }).join("");
      return `${segments.map((segment)=>segment.length>1?`<polyline points="${segment.join(" ")}" class="temp-line t${sourceIndex%4}"></polyline>`:"").join("")}${markers}`;
    }).join("");
    const allTicks=timeline.resolution==="daily"?(timeline.intervals||[]).map((row)=>({timestamp_utc:row.start_utc,label:String(row.local_date||"").slice(5)})):(timeline.axis_ticks||[]);
    const tickStride=Math.max(1,Math.ceil((allTicks.length-1)/4));
    const visibleTicks=allTicks.filter((_tick,index)=>index===0||index===allTicks.length-1||(index%tickStride===0&&allTicks.length-1-index>=tickStride));
    const ticks=visibleTicks.map((tick,index,array)=>`<text x="${xFor(tick.timestamp_utc)}" y="172" text-anchor="${index===0?"start":index===array.length-1?"end":"middle"}">${esc(tick.label)}</text>`).join("");
    const label=`${timeline.start_date}${timeline.start_date===timeline.end_date?"":`–${timeline.end_date}`} · ${timeline.timezone} · ${timeline.resolution}`;
    const clipId=`hei-temp-plot-${++this.temperatureChartSequence}`;
    return `<div class="temp-chart-shell"><svg class="temp-chart" viewBox="0 0 ${chartWidth} ${chartHeight}" preserveAspectRatio="xMidYMid meet" role="img" aria-label="Validated ${esc(timeline.resolution)} temperature timeline for ${esc(label)}"><defs><clipPath id="${clipId}"><rect x="${plotLeft}" y="${plotTop}" width="${plotRight-plotLeft}" height="${plotBottom-plotTop}"></rect></clipPath></defs>${yAxis}<line class="temp-axis" x1="${plotLeft}" x2="${plotRight}" y1="${plotBottom}" y2="${plotBottom}"></line><g class="temp-plot" clip-path="url(#${clipId})">${rendered}</g>${ticks}</svg></div><p class="muted temp-chart-caption">${esc(label)} · ${timeline.available_interval_count}/${timeline.expected_interval_count} intervals contain validated evidence. Gaps are not interpolated. Focus or tap a point for source, min/max, coverage and quality.</p>`;
  }

  roadmap(title, version, text) {
    return `<section class="roadmap card"><ha-icon icon="mdi:timeline-clock-outline"></ha-icon><h2>${title}</h2><b>${version}</b><p>${text}</p><p>No illustrative values are shown as measurements.</p></section>`;
  }

  historyView() {
    return `<section class="card page-card"><div class="section-head"><div><h2>Validated Energy History</h2><p>Canonical actuals, explicit uncertainty, bounded pagination and CSV export.</p></div><div><button class="csv">Export CSV</button> <button class="refresh">Refresh</button></div></div>
      ${this.periodControls()}
      ${this.siteRecoveryStatus && this.siteRecoveryStatus !== "available" ? `<p class="warning">Recovered site evidence unavailable: ${esc(this.siteRecoveryStatus.replaceAll("_", " "))}.</p>` : ""}
      ${this.periodSummary()}
      <article class="card pv-history"><h2>PV and grid history</h2>${this.pvHistoryChart()}</article>
      ${this.reconstructionView()}
      <div class="grid temperature-history"><article class="card"><h2>Indoor temperature history</h2>${this.historyTemperatureTimeline("indoor")}</article><article class="card"><h2>Outdoor temperature history</h2>${this.historyTemperatureTimeline("outdoor")}</article></div>
      ${this.recentTable(this.history)}<div class="pager"><button class="previous" ${this.historyOffset===0?"disabled":""}>Previous</button><span>Showing ${this.history.length?this.historyOffset+1:0}–${this.historyOffset+this.history.length} of ${this.historyTotal}</span><button class="next" ${this.historyOffset+this.history.length>=this.historyTotal?"disabled":""}>Next</button></div></section>`;
  }

  periodOptions() {
    const options = [["today","Today"],["yesterday","Yesterday"],["day_2","−2 days"],["day_3","−3 days"],["day_4","−4 days"],["day_5","−5 days"],["day_6","−6 days"],["day_7","−7 days"],["this_week","This week"],["previous_week","Previous week"],["last_7_completed","Last 7 completed days"],["this_month","This month"],["previous_month","Previous month"],["older_month","Older month"],["this_year","This year"],["previous_year","Previous year"],["current_season","Current energy season"],["previous_season","Previous energy season"],["custom","Custom range"]];
    return options.map(([value,label])=>`<option value="${value}" ${this.historyPreset===value?"selected":""}>${label}</option>`).join("");
  }

  periodControls() {
    return `<div class="period"><label>Period <select class="period-select">${this.periodOptions()}</select></label><label class="conditional ${this.historyPreset==="older_month"?"visible":""}">Older month <input class="older-month" type="month" value="${esc(this.historyOlderMonth || "")}"></label><label class="conditional ${this.historyPreset==="custom"?"visible":""}">From <input class="start-date" type="date" value="${esc(this.historyStart || "")}"></label><label class="conditional ${this.historyPreset==="custom"?"visible":""}">To <input class="end-date" type="date" value="${esc(this.historyEnd || "")}"></label><button class="apply-period">Apply</button></div>`;
  }

  historyTemperatureTimeline(role) {
    return this.temperatureTimeline(role);
  }

  pvHistoryChart() {
    const records=[...this.history].reverse();
    const series=[["PV","pv_kwh","pv"],["Import","import_kwh","grid-import"],["Export","export_kwh","grid-export"],["PV self-use","pv_consumed_on_site_kwh","self-use"],["Household","household_kwh","household"]];
    const evidenceValue=(record,key)=>record.energy?.[key]??(this.siteRecovery(record,key)?.status==="provisional_partial"?this.siteRecovery(record,key).value_kwh:null);
    const values=records.flatMap((record)=>series.map(([,key])=>evidenceValue(record,key)).filter((value)=>value!=null));
    if(!values.length)return `<div class="empty">PV/grid sources are unavailable for this period.</div>`;
    const max=Math.max(1,...values),firstDay=Date.parse(records[0].local_date+"T00:00:00Z"),lastDay=Date.parse(records.at(-1).local_date+"T00:00:00Z"),daySpan=Math.max(1,Math.round((lastDay-firstDay)/86400000)),width=Math.max(2,240/Math.max(1,daySpan+1));
    const y=(value)=>95-70*Number(value)/max;const axis=this.axisTicks(0,max).map((value)=>`<g><line x1="38" x2="292" y1="${y(value)}" y2="${y(value)}"/><text x="2" y="${y(value)+3}">${n(value,1)} kWh</text></g>`).join("");const dateTicks=[records[0],records.at(-1)].map((record,index)=>`<text x="${index?292:38}" y="116" text-anchor="${index?"end":"start"}">${esc(record.local_date)}</text>`).join("");
    return `<svg class="pv-chart" viewBox="0 0 300 120" role="img" aria-label="Daily measured PV, import, export, self-use and household electricity with numeric kWh axis">${axis}${dateTicks}${records.map((record)=>{const day=Math.round((Date.parse(record.local_date+"T00:00:00Z")-firstDay)/86400000);return series.map(([label,key,css],seriesIndex)=>{const value=evidenceValue(record,key);if(value==null)return "";const provisional=record.energy?.[key]==null;const recovered=this.siteRecovery(record,key);return `<rect opacity="${provisional?.55:1}" class="${css}" x="${38+day*250/daySpan}" y="${y(value)}" width="${width/series.length}" height="${70*value/max}" transform="translate(${seriesIndex*width/series.length} 0)"><title>${esc(record.local_date)} · ${label}: ${n(value)} kWh · ${provisional?`provisional partial · ${esc(this.siteRecoveryDetail(recovered))}`:esc(record.quality)}</title></rect>`;}).join("");}).join("")}</svg><div class="legend">${series.map(([label,,css])=>`<i class="dot ${css}"></i>${label}`).join(" ")}<span>Self-sufficiency ${n(this.historySummary?.energy?.self_sufficiency_percent)}% · PV self-consumption ${n(this.historySummary?.energy?.pv_self_consumption_percent)}%</span></div>`;
  }

  periodSummary() {
    const energy = this.historySummary?.energy;
    const coverage=this.historyCoverage || this.historySummary?.period_coverage;
    const dates=coverage?.date_coverage; const meter=coverage?.meter_coverage; const allocation=coverage?.allocation_coverage;
    const representativeCoverage=(role)=>{const source=this.representativeSource(role);if(!source)return "Not configured";const item=coverage?.temperature_coverage?.[source.source_id];return item?`${n(item.coverage_percent,0)}%` : "Unavailable";};
    const layer=(name,item,percent)=>`<span>${esc(name)} ${percent} <b class="quality ${esc(item?.quality || (item?.complete?"good":"partial"))}">${esc(item?.quality || (item?.complete?"good":"partial"))}</b></span>`;
    const temperatureLayer=(role)=>{const source=this.representativeSource(role);if(!source)return `<span>${esc(role)} not configured</span>`;const item=coverage?.temperature_coverage?.[source.source_id];return layer(role,item,representativeCoverage(role));};
    const heading=`<div class="quality-layers"><b>${esc(this.selectedPeriod?.label || "Selected period")}</b><span>${esc(this.selectedPeriod?.start_date || "—")}–${esc(this.selectedPeriod?.end_date || "—")}</span>${layer("dates",dates,n(dates?.coverage_percent ?? coverage?.coverage_percent,0)+"%")}${layer("meter",meter,n(meter?.coverage_percent,0)+"%")}${layer("allocation",allocation,allocation?.coverage_percent==null?"unknown":n(allocation.coverage_percent,0)+"%")} ${temperatureLayer("indoor")} ${temperatureLayer("outdoor")} ${this.quality({quality:coverage?.quality||"missing",quality_basis:coverage?.quality_basis})}</div>`;
    if(!energy)return `${heading}<div class="empty">No complete daily records in the selected period.</div>`;
    return `${heading}<div class="mini-stats period-summary"><span>Household <b>${n(energy.household_kwh)} kWh</b><small>Known ${n(this.historySummary?.known_household_kwh)} kWh</small></span><span>Heating <b>${n(energy.space_heating_kwh)} kWh</b><small>Known ${n(energy.known_space_heating_kwh)} kWh</small></span><span>DHW <b>${this.evidence(energy.dhw_kwh,energy.known_operational_dhw_kwh??energy.known_dhw_kwh)}</b></span><span>Heating + DHW <b>${this.evidence(energy.heating_and_dhw_kwh,addNullable(energy.known_operational_space_heating_kwh??energy.known_space_heating_kwh,energy.known_operational_dhw_kwh??energy.known_dhw_kwh))}</b></span><span>Cooling <b>${n(energy.cooling_kwh)} kWh</b></span><span>PV <b>${n(energy.pv_kwh)} kWh</b></span><span>Import / export <b>${n(energy.import_kwh)} / ${n(energy.export_kwh)} kWh</b></span></div>${coverage?.missing_dates?.length?`<p class="warning">Missing dates: ${coverage.missing_dates.map(esc).join(", ")}</p>`:""}`;
  }

  settingsView() {
    if (!this.settings) return `<section class="card page-card"><h2>Administrator access required</h2><p>Overview and History remain available. Integration mappings and database details are restricted to administrators.</p></section>`;
    if (!this.settings.configured) return `<section class="card page-card"><h2>Setup required</h2><p>Add the integration from Settings → Devices & services.</p></section>`;
    const representative=(role)=>{const source=this.representativeSource(role);const item=source?this.selectedRecord()?.temperatures?.[source.source_id]:null;return source?`${esc(source.display_name)} · ${n(item?.latest_value)}${item?.latest_value==null?"":" °C"} · ${esc(item?.quality||"unavailable")} · ${esc(item?.latest_timestamp||"no validated timestamp")}`:"Not configured";};
    const diagnosticRows=(this.temperatureDiagnostics?.sources||[]).map((row)=>`<tr><td>${esc(row.display_name)}<br>${row.configured&&row.enabled?"configured · enabled":"disabled or unavailable"}</td><td><code>${esc(row.source_id)}</code><br><code>${esc(row.entity_id)}</code><br>${row.attribute?`attribute <code>${esc(row.attribute)}</code>`:"entity state"}</td><td>${esc(row.live_state??"unavailable")} ${esc(row.live_unit||"")}<br>${esc(row.live_last_updated||"no update")}<br>${row.attribute_available?"attribute valid":"attribute unavailable"} · ${esc(row.unit_validation||"unknown unit")}</td><td>${row.recorder_state_rows||0} states / ${row.recorder_statistics_rows||0} statistics<br>${esc(row.available_start||"—")}–${esc(row.available_end||"—")}<br>${n(row.validated_coverage_seconds,0)} validated seconds</td><td>${row.persisted_valid_hourly_summaries||0} hourly / ${row.persisted_valid_daily_summaries||0} daily<br>${row.temperature_only_hourly_summaries||0} / ${row.temperature_only_daily_summaries||0} temperature-only<br>${n(row.persisted_hourly_coverage_percent,1)}% · ${row.missing_interval_count||0} missing</td><td>${esc(row.pipeline_stage).replaceAll("_"," ")}<br>${esc(row.mapping_eligibility?.reason||"mapping checked").replaceAll("_"," ")}<br>${row.recoverable_missing_interval_count||0} recoverable / ${row.nonrecoverable_interval_count||0} blocked</td><td>${esc((row.invalid_reasons||[]).join(", ")||"—")}<br>${esc((row.rejected_samples||[]).map((item)=>item.reason).join(", ")||"—")}</td></tr>`).join("");
    const diagnosticSetup=this.temperatureDiagnostics?.configuration_status==="not_configured"?'<p class="warning">No temperature source is configured. <a href="/config/integrations/integration/home_energy_intelligence">Open integration options</a> to add one; no source will be inferred.</p>':"";
    const localToday=String(this.overviewData?.cutoff_local||"").slice(0,10);
    const startDefault=this.temperatureRecoveryStart||this.temperatureBackfillJob?.start_date||this.temperatureDiagnostics?.requested_start||localToday;
    const endDefault=this.temperatureRecoveryEnd||this.temperatureBackfillJob?.end_date||this.temperatureDiagnostics?.requested_end||localToday;
    const job=this.temperatureBackfillJob; const jobDetails=job?.details||job||{};
    const jobOutcome=jobDetails.outcome||job?.status;
    const jobOutcomeLabel={records_recovered:"Records recovered",no_changes_needed:"No changes needed",no_records_recovered_action_required:"No records recovered — action required",preview_no_recoverable_records_action_required:"No recoverable records in preview — action required",preview_ready:"Preview ready"}[jobOutcome]||String(jobOutcome||"queued").replaceAll("_"," ");
    const jobClass=["records_recovered","no_changes_needed","completed"].includes(jobOutcome)?"good":["failed","no_records_recovered_action_required","preview_no_recoverable_records_action_required"].includes(jobOutcome)?"missing":"partial";
    const reasonRows=(jobDetails.skip_reasons||[]).slice(-25).map((row)=>`<li>${esc(row.date||row.interval_start_utc||"interval")} · ${esc(row.source_id||"source")} · ${esc(row.reason||row.error||"skipped").replaceAll("_"," ")}</li>`).join("");
    const repairChanges=Number(this.temperatureRepairResult?.changed_hourly_records||0)+Number(this.temperatureRepairResult?.changed_daily_records||0);
    const repairOutstanding=(this.temperatureDiagnostics?.sources||[]).reduce((total,row)=>total+Number(row.missing_interval_count||0),0);
    const repairActionRequired=Boolean(this.temperatureRepairResult&&repairChanges===0&&repairOutstanding>0);
    const jobResult=job?`<div class="backfill-result"><p class="quality ${jobClass}">${esc(jobOutcomeLabel)}</p><p>Status ${esc(job.status||"unknown")}${job.cancel_requested?" · cancellation requested":""} · processed ${jobDetails.processed_days||0} day(s) · ${job.dry_run?"would insert":"inserted"} ${jobDetails.inserted_hourly||0} hourly / ${jobDetails.inserted_daily||0} daily · ${job.dry_run?"would update":"updated"} ${jobDetails.updated_hourly||0} / ${jobDetails.updated_daily||0} · unchanged ${jobDetails.unchanged_hourly||0} / ${jobDetails.unchanged_daily||0} · skipped ${jobDetails.skipped||0} · failed ${jobDetails.failed||0}.</p><p>Before ${esc(JSON.stringify(jobDetails.temperature_summaries_before||{}))} · after ${esc(JSON.stringify(jobDetails.temperature_summaries_after||{}))} · net ${esc(JSON.stringify(jobDetails.net_new_temperature_summaries||{}))}.</p>${reasonRows?`<details><summary>Skipped and blocked intervals</summary><ul>${reasonRows}</ul></details>`:""}${["queued","running"].includes(job.status)&&!job.cancel_requested?'<button class="primary temperature-backfill-cancel">Cancel backfill</button>':""}</div>`:"";
    const previewRows=(this.historicalEnergyPreview?.records||[]).flatMap(day=>Object.entries(day.allocations||{}).map(([id,a])=>`<tr><td>${esc(day.local_date)}</td><td>${esc(id)}</td><td>${n(a.meter_kwh,3)}<br>${esc(a.source_provenance?.meter_evidence_status)}</td><td>${n(a.categories?.confirmed_heating??a.categories?.heating,3)}</td><td>${n(a.categories?.dhw,3)}</td><td>${n(a.categories?.heating_assumed,3)}</td><td>${n(a.categories?.heating_selected,3)} / ${n(a.categories?.cooling_selected,3)}</td><td>${n(a.categories?.idle??a.categories?.standby,3)} / ${n(a.categories?.cooling,3)}</td><td>${n(a.categories?.unknown,3)} / ${n(a.residual_kwh,3)}</td><td>${n(a.source_provenance?.meter_coverage_seconds,0)} / ${n(a.source_provenance?.meter_expected_seconds,0)} s · mode ${n(a.coverage_percent,1)}%</td><td>${esc(a.source_provenance?.energy_entity_id)} · ${esc(a.source_provenance?.state_entity_id)}<br>${esc(a.authoritative_counter_source)} · ${esc(a.source_provenance?.historical_mode_source)} · ${esc(a.quality)}<br>${esc(a.source_provenance?.first_observation_utc)} – ${esc(a.source_provenance?.last_observation_utc)}<br>${esc((day.errors||[]).filter(e=>String(e.source||'').includes(id)).map(e=>e.error).join(', '))}</td></tr>`)).join("");
    const siteRows=(this.historicalEnergyPreview?.records||[]).flatMap(day=>Object.entries(day.site||{}).map(([name,s])=>`<tr><td>${esc(day.local_date)}</td><td>${esc(name)}</td><td>${n(s.meter_kwh,3)}</td><td>${esc(s.status)}</td><td>${n(s.covered_seconds,0)} / ${n(s.period_seconds,0)} s</td><td>${esc(s.source)} · rejected ${n(s.rejected_count,0)} · resets ${n(s.reset_count,0)}</td></tr>`)).join("");
    const estimates=(this.historicalEnergyPreview?.records||[]).flatMap(day=>Object.entries(day.allocations||{}).flatMap(([id,a])=>Object.entries(a.categories||{}).filter(([key])=>key.endsWith('_power_estimate')).map(([key,value])=>`${esc(day.local_date)} ${esc(id)} ${esc(key)}: ${n(value,3)} kWh`))).join('<br>');
    const gaps=(this.historicalEnergyPreview?.records||[]).flatMap(day=>Object.entries(day.allocations||{}).flatMap(([id,a])=>(a.source_provenance?.missing_intervals||[]).map(g=>`${esc(day.local_date)} ${esc(id)}: ${esc(g.reason)} ${esc(g.start)} – ${esc(g.end)}`))).join('<br>');
    const energyPreview=this.historicalEnergyPreview?`<div class="table-wrap"><table><thead><tr><th>Day</th><th>Equipment</th><th>Observed kWh (see coverage)</th><th>Heat confirmed</th><th>DHW</th><th>Heat assumed</th><th>AC selected heat / cool</th><th>Idle / cooling</th><th>Unknown / residual</th><th>Coverage</th><th>Source / quality / limitations</th></tr></thead><tbody>${previewRows||'<tr><td colspan="11">No configured equipment evidence.</td></tr>'}</tbody></table></div><p>Power-informed estimates: ${estimates||'Unavailable'}</p><p>Missing intervals: ${gaps||'None reported'}</p><div class="table-wrap"><table><thead><tr><th>Day</th><th>Site meter</th><th>Observed kWh</th><th>Evidence</th><th>Coverage</th><th>Source / limitations</th></tr></thead><tbody>${siteRows}</tbody></table></div>`:"";
    const previewStatus=this.historicalPreviewStatus?.state==="loading"?'<p role="status">Loading historical energy preview…</p>':this.historicalPreviewStatus?.state==="success"?'<p role="status">Historical energy preview completed.</p>':this.historicalPreviewStatus?.state==="error"?`<p role="alert" class="warning">Preview failed${this.historicalPreviewStatus.code!=null?` (${esc(this.historicalPreviewStatus.code)})`:""}: ${esc(this.historicalPreviewStatus.message)}</p>`:"";
    const recoveryPlans=this.historicalEnergyPreview?.recovery_dry_run;
    const recoverySummary=Array.isArray(recoveryPlans)?`<p>Recovery dry run: ${recoveryPlans.reduce((n,p)=>n+(p.records||[]).length,0)} provisional source-day records; ${recoveryPlans.reduce((n,p)=>n+(p.skipped||[]).length,0)} skipped. No records were written.</p><button class="primary electricity-recovery-start">Start provisional recovery</button>`:"";
    const recoveryJob=this.electricityRecoveryJob; const recoveryDetails=recoveryJob?JSON.parse(recoveryJob.details_json||"{}"):{};
    const recoveryProgress=recoveryJob?`<p role="status">Recovery ${esc(recoveryJob.status)} · processed ${n(recoveryDetails.processed_days||0,0)} days · inserted ${n(recoveryDetails.inserted||0,0)} · skipped ${n(recoveryDetails.skipped||0,0)}${recoveryDetails.error?` · error ${esc(recoveryDetails.error)}`:""}</p>${["queued","running"].includes(recoveryJob.status)?'<button class="electricity-recovery-cancel">Cancel recovery</button>':""}`:"";
    return `<section class="settings-grid">
      <article class="card page-card"><h2>Processing</h2><dl><dt>Time zone</dt><dd>${esc(this.settings.timezone)}</dd><dt>Cycle</dt><dd>${esc(this.settings.cycle_hours)} hours</dd><dt>Floor area</dt><dd>${n(this.settings.floor_area_m2, 0)} m²</dd><dt>Database</dt><dd>${n(this.settings.database_size_bytes / 1024, 0)} KiB</dd><dt>Schema</dt><dd>v${esc(this.settings.storage?.schema_version)} / v${esc(this.settings.storage?.target_schema_version)}</dd><dt>Startup compaction</dt><dd>${this.settings.storage?.startup_vacuum_enabled ? "Enabled" : "Disabled"}</dd><dt>Backup policy</dt><dd>Protected SQLite backup recommended before migration</dd><dt>InfluxDB backfill</dt><dd>${this.settings.influx_enabled ? "Enabled (read-only)" : "Disabled"}</dd></dl>
      <a class="primary" href="/config/integrations/integration/home_energy_intelligence">Open integration options</a></article>
      <article class="card page-card"><h2>Entity mapping</h2><div class="mapping">${this.settings.mapping.map((row) => `<div><span>${esc(row.label)}</span><code>${row.entity_id ? esc(row.entity_id) : "Not selected"}</code></div>`).join("")}</div></article>
      <article class="card page-card notice"><h2>Representative temperatures</h2><p><b>Indoor:</b> ${representative("indoor")}</p><p><b>Measured outdoor:</b> ${representative("outdoor")}</p><p class="muted">Selections are independent. A weather provider or water-circuit sensor is never substituted.</p></article>
      ${this.evidenceExportControls()}
      ${this.liveModeExportControls()}
      <article class="card page-card"><h2>Historical site reconstruction</h2><p>Preview and explicitly save the October 2026 CSV. Source mappings are unverified and estimates remain separate from stored electricity and COP.</p><input class="reconstruction-file" type="file" accept=".csv,text/csv"> <button class="reconstruction-save" ${!this.reconstructionBytes?'disabled':''}>Save estimate</button> <button class="reconstruction-remove">Remove saved estimate</button>${this.reconstructionError?`<p role="alert">${esc(this.reconstructionError)}</p>`:this.siteReconstruction?`<p role="status">${esc(this.siteReconstruction.month)} ${this.siteReconstruction.stored?'saved':'preview loaded'}; select that period in History or House Thermal Profile.</p>`:""}</article>
      <article class="card page-card notice"><h2>Temperature pipeline diagnostics and recovery</h2><p>Choose 1–31 local dates. Diagnosis is read-only. “Repair existing summaries” only updates energy records that already exist; temperature-only backfill can create independent temperature history without creating electricity.</p><div class="backfill-controls"><label>Start <input class="temperature-start" type="date" value="${esc(startDefault)}"></label><label>End <input class="temperature-end" type="date" value="${esc(endDefault)}"></label><label><input class="temperature-attest" type="checkbox" ${this.temperatureRecoveryAttest?"checked":""}> I attest the current source mapping applied throughout this range</label></div><p><button class="primary temperature-diagnostics">Diagnose</button> <button class="primary temperature-repair">Repair existing summaries</button> <button class="primary temperature-backfill-preview">Preview temperature-only backfill</button> <button class="primary temperature-backfill-start">Start temperature-only backfill</button></p>${this.temperatureRepairResult?`<p class="quality ${repairActionRequired||this.temperatureRepairResult.error_count?"missing":this.temperatureRepairResult.skipped_repair_count?"partial":"good"}">${repairActionRequired?"No records recovered — action required. ":""}Processed ${this.temperatureRepairResult.processed_days} day(s); updated ${this.temperatureRepairResult.changed_hourly_records} hourly and ${this.temperatureRepairResult.changed_daily_records} daily record(s); skipped ${this.temperatureRepairResult.sources_skipped_complete||0} complete source/day(s); blocked ${this.temperatureRepairResult.skipped_repair_count||0}; ${this.temperatureRepairResult.error_count||0} error(s).</p>`:""}${jobResult}${diagnosticSetup}${this.temperatureDiagnostics?`<div class="table-wrap"><table><thead><tr><th>Source</th><th>IDs</th><th>Live</th><th>Recorder evidence</th><th>Persisted</th><th>Stage / mapping</th><th>Invalid/rejected</th></tr></thead><tbody>${diagnosticRows}</tbody></table></div><p class="muted">Expected ${this.temperatureDiagnostics.expected_hourly_intervals||0} completed intervals; Recorder queries ${this.temperatureDiagnostics.estimated_recorder_query_count||0}; energy rows ${esc(JSON.stringify(this.temperatureDiagnostics.energy_history_records||{}))}; temperature-only rows ${esc(JSON.stringify(this.temperatureDiagnostics.temperature_only_history_records||{}))}. Missing details are capped at 200 displayed intervals per source. Future hours are never counted.</p>`:'<p class="muted">Diagnose to locate the first missing stage before writing any summaries.</p>'}</article>
       <article class="card page-card notice"><h2>Historical energy preview</h2><p>Read-only; no data is saved. Attestation asserts that all selected current equipment, mode and source mappings applied throughout the chosen range; it does not verify meter values. Counter increments crossing day boundaries or gaps remain unmeasured. Coverage below the expected duration is a partial known subtotal, not a full-day total.</p><label><input class="historical-evidence-only" type="checkbox" ${this.historicalEvidenceOnly?"checked":""}> Evidence-only preview — unverified historical mapping; cannot be combined with attestation.</label><p><button class="primary historical-energy-preview" ${this.historicalPreviewStatus?.state==="loading"?"disabled":""}>Preview historical energy</button></p>${previewStatus}${this.historicalEnergyPreview?.evidence_only?'<p class="warning">Evidence-only preview: unverified historical mapping.</p>':""}${recoverySummary}${recoveryProgress}${energyPreview}</article><article class="card page-card notice"><h2>Data guarantees</h2><p>Recorder is read-only. In this historical preview unknown and residual electricity stay separate from assumed heating. Live reporting follows its configured policy. Idle remains separate, gaps remain gaps, and unrelated circuit sensors are never substituted.</p></article>
    </section>`;
  }

  liveModeExportControls() {
    const pumps=(this.equipment||[]).filter(e=>e.kind==='heat_pump'&&e.enabled);
    const status=this.liveModeStatus||{};
    return `<article class="card page-card notice"><h2>Live Ecodan mode reporting (v3)</h2><p>Administrator-only, read-only snapshot of configured actual-operation state, Home Assistant last_changed / last_updated / last_reported, and verified integration ownership. A recent HA report is not proof of fresh device communication. Nothing is stored or reclassified.</p><label>Heat pump <select class="live-mode-equipment">${pumps.map(e=>`<option value="${esc(e.equipment_id)}" ${this.liveModeEquipment===e.equipment_id?'selected':''}>${esc(e.display_name)}</option>`).join('')}</select></label> <button class="primary live-mode-export" ${status.state==='loading'||!pumps.length?'disabled':''}>Download live mode reporting JSON (v3)</button>${status.state==='loading'?'<p role="status">Reading current state…</p>':status.state==='success'?'<p role="status">Live evidence download prepared.</p>':status.state==='error'?`<p role="alert">${esc(status.code||'export_failed')}: ${esc(status.message)}</p>`:''}</article>`;
  }

  async downloadLiveModeEvidence() {
    this.liveModeEquipment=this.shadowRoot.querySelector('.live-mode-equipment')?.value||'';
    this.liveModeStatus={state:'loading'};this.render();
    try {
      if(!this.liveModeEquipment)throw new Error('Select a configured heat pump');
      const response=await this._hass.callWS({type:'home_energy_intelligence/live_mode_evidence',equipment_id:this.liveModeEquipment});
      const link=document.createElement('a');link.href=URL.createObjectURL(new Blob([response.json],{type:'application/json'}));link.download=response.filename;link.click();URL.revokeObjectURL(link.href);
      this.liveModeStatus={state:'success'};
    } catch(error){this.liveModeStatus={state:'error',code:error?.code,message:error?.message||String(error)};}
    this.render();
  }

  evidenceExportControls() {
    const pumps=(this.equipment||[]).filter(e=>e.kind==='heat_pump');
    const status=this.evidenceExportStatus||{};
    return `<article class="card page-card notice"><h2>Historical Ecodan evidence export</h2><p>Read-only. Evidence export queries the selected state entity; the increment trace also reads configured equipment and site sources for the existing preview.</p><label>Heat pump <select class="evidence-export-equipment">${pumps.map(e=>`<option value="${esc(e.equipment_id)}">${esc(e.display_name)}</option>`).join('')}</select></label> <label>State entity <input class="evidence-export-entity" value="${esc(this.evidenceExportEntity||'sensor.toplotna_operation_status')}"></label> <label>Start <input type="date" class="evidence-export-start" value="${esc(this.evidenceExportStart??'2026-10-01')}"></label> <label>End <input type="date" class="evidence-export-end" value="${esc(this.evidenceExportEnd??'2026-10-31')}"></label> <button class="primary evidence-export" ${status.state==='loading'?'disabled':''}>Download Ecodan Evidence JSON</button> <button class="primary increment-trace-export" ${status.state==='loading'?'disabled':''}>Download Ecodan Increment Trace JSON</button> <button class="primary persisted-daily-allocation" ${status.state==='loading'?'disabled':''}>Download persisted daily allocation JSON (Start date)</button> <label>Checkpoint start UTC <input class="checkpoint-replay-start" placeholder="2026-11-13T17:00:00Z" value="${esc(this.checkpointReplayStart||'')}"></label> <button class="primary checkpoint-replay" ${status.state==='loading'?'disabled':''}>Download checkpoint Recorder replay JSON</button><p class="muted">For an increment trace, select 1–7 consecutive local dates.</p>${status.state==='loading'?'<p role="status">Collecting evidence…</p>':status.state==='success'?'<p role="status">Evidence download prepared.</p>':status.state==='error'?`<p role="alert">${esc(status.code||'export_failed')}: ${esc(status.message)}</p>`:''}</article>`;
  }

  async downloadCheckpointReplay() {
    const root=this.shadowRoot;const equipment=root.querySelector('.evidence-export-equipment')?.value;
    this.evidenceExportStart=root.querySelector('.evidence-export-start')?.value||'';
    this.evidenceExportEnd=root.querySelector('.evidence-export-end')?.value||'';
    this.evidenceExportEntity=root.querySelector('.evidence-export-entity')?.value||'';
    this.checkpointReplayStart=root.querySelector('.checkpoint-replay-start')?.value||'';
    this.evidenceExportStatus={state:'loading'};this.render();
    try {if(!this.evidenceExportStart||!this.checkpointReplayStart)throw new Error('Select a local date and checkpoint start in UTC');
      const response=await this._hass.callWS({type:'home_energy_intelligence/checkpoint_recorder_replay',local_date:this.evidenceExportStart,equipment_id:equipment,checkpoint_start_utc:this.checkpointReplayStart});
      const link=document.createElement('a');link.href=URL.createObjectURL(new Blob([response.json],{type:'application/json'}));link.download=response.filename;link.click();URL.revokeObjectURL(link.href);this.evidenceExportStatus={state:'success'};
    } catch(error){this.evidenceExportStatus={state:'error',code:error?.code,message:error?.message||String(error)};}this.render();
  }

  async downloadPersistedDailyAllocation() {
    const root=this.shadowRoot;
    this.evidenceExportStart=root.querySelector('.evidence-export-start')?.value||'';
    this.evidenceExportEnd=root.querySelector('.evidence-export-end')?.value||'';
    this.evidenceExportEntity=root.querySelector('.evidence-export-entity')?.value||'';
    this.evidenceExportStatus={state:'loading'};this.render();
    try {if(!this.evidenceExportStart)throw new Error('Select a Start date');
      const response=await this._hass.callWS({type:'home_energy_intelligence/persisted_daily_allocation_export',local_date:this.evidenceExportStart});
      const link=document.createElement('a');link.href=URL.createObjectURL(new Blob([response.json],{type:'application/json'}));link.download=response.filename;link.click();URL.revokeObjectURL(link.href);this.evidenceExportStatus={state:'success'};
    } catch(error){this.evidenceExportStatus={state:'error',code:error?.code,message:error?.message||String(error)};}this.render();
  }

  async downloadEcodanEvidence(trace=false) {
    const root=this.shadowRoot;const equipment=root.querySelector('.evidence-export-equipment')?.value;
    this.evidenceExportEntity=root.querySelector('.evidence-export-entity')?.value||'';this.evidenceExportStart=root.querySelector('.evidence-export-start')?.value||'';this.evidenceExportEnd=root.querySelector('.evidence-export-end')?.value||'';
    this.evidenceExportStatus={state:'loading'};this.render();
    try{let dates;if(trace){const daysIn=(y,m)=>[31,(y%4===0&&(y%100!==0||y%400===0))?29:28,31,30,31,30,31,31,30,31,30,31][m-1];const parse=value=>{if(!/^\d{4}-\d{2}-\d{2}$/.test(value))throw new Error('Select valid start and end dates');const [y,m,d]=value.split('-').map(Number);if(y<1||m<1||m>12||d<1||d>daysIn(y,m))throw new Error('Select valid start and end dates');return [y,m,d];};let [y,m,d]=parse(this.evidenceExportStart);parse(this.evidenceExportEnd);if(this.evidenceExportEnd<this.evidenceExportStart)throw new Error('End date must not precede start date');dates=[];while(true){const current=`${String(y).padStart(4,'0')}-${String(m).padStart(2,'0')}-${String(d).padStart(2,'0')}`;dates.push(current);if(current===this.evidenceExportEnd)break;if(dates.length>=7)throw new Error('Select at most 7 calendar days');if(++d>daysIn(y,m)){d=1;if(++m>12){m=1;y++;}}}}const response=await this._hass.callWS(trace?{type:'home_energy_intelligence/ecodan_increment_trace_export',equipment_id:equipment,state_entity:this.evidenceExportEntity,dates}:{type:'home_energy_intelligence/ecodan_evidence_export',equipment_id:equipment,state_entity:this.evidenceExportEntity,start_date:this.evidenceExportStart,end_date:this.evidenceExportEnd});const link=document.createElement('a');link.href=URL.createObjectURL(new Blob([response.json],{type:'application/json'}));link.download=response.filename;link.click();URL.revokeObjectURL(link.href);this.evidenceExportStatus={state:'success'};}
    catch(error){this.evidenceExportStatus={state:'error',code:error?.code,message:error?.message||String(error)};}this.render();
  }

  content() {
    if (this.loading) return `<div class="loading"><ha-circular-progress active></ha-circular-progress><span>Loading validated records…</span></div>`;
    if (this.error) return `<div class="error">${esc(this.error)}</div>`;
    if (this.active === "overview") return this.overview();
    if (this.active === "history") return this.historyView();
    if (this.active === "settings") return this.settingsView();
    if (this.active === "thermal") return this.thermalView();
    if (this.active === "cop") return this.copView();
    return this.forecastView();
  }

  forecastView() {
    const data=this.energyForecast;
    if(!data)return `<section class="card page-card"><h2>Energy forecast</h2><button class="forecast-refresh">Load forecast</button><p>${esc(this.forecastError||'Forecast not loaded.')}</p></section>`;
    const weatherLabels={hourly_forecast:'Hourly weather forecast',daily_provider_mean:'Provider daily mean',daily_estimated_mean:'Estimated daily mean from min/max',daily_incomplete:'Daily weather incomplete',daily_invalid_min_max:'Invalid daily min/max',hourly_incomplete:'Hourly weather incomplete',missing_weather:'Missing weather',hourly:'Hourly weather forecast',daily:'Provider daily mean'};
    const rows=(data.days||[]).map(row=>`<tr><td>${esc(row.date)}</td><td>${n(row.weather_mean_c)} / ${n(row.weather_min_c)} / ${n(row.weather_max_c)}</td><td>${n(row.flow_temperature_c)}</td><td>${n(row.heating_thermal_kwh)}</td><td>${n(row.heating_cop)}</td><td>${n(row.dhw_cop)}</td><td>${n(row.heating_electricity_kwh)}</td><td>${n(row.dhw_electricity_kwh)}</td><td>${n(row.total_electricity_kwh)}${row.actual_ecodan_kwh!=null?`<br><small>Measured ${n(row.actual_ecodan_kwh)} through ${esc(row.actual_cutoff_utc)}; remaining ${n(row.remaining_electricity_kwh)}</small>`:''}</td><td>${esc(row.quality)} · ${esc(weatherLabels[row.weather_source]||'Weather unavailable')}${row.weather_uncertainty?`<br><small>${esc(row.weather_uncertainty)}</small>`:''}</td></tr>`).join('');
    const history=(data.snapshots||[]).map(item=>`<li>${esc(item.issued_at)} · ${esc(item.issuance_kind)} · ${esc(item.model_version)}</li>`).join('');
    const target=data.days?.[0]?.date;const baselineRows=(data.baselines||[]).map(item=>{const day=(item.days||[]).find(row=>row.date===target);return `<tr><td>${esc(item.issuance_date)}</td><td>${esc(item.issued_at)}</td><td>${n(day?.total_electricity_kwh)}</td></tr>`;}).join('');
    const horizon=this.forecastHorizon||'monthly';const periodRows=(data.periods?.[horizon]||[]).map(row=>{const version=data.period_versions?.[`${horizon}:${row.start_date}:${row.end_date}`]||{},reasons=Object.entries(row.actual_exclusion_reasons||{}).map(([reason,count])=>`${reason.replaceAll('_',' ')}: ${count}`).join('; ');return `<tr><td>${esc(row.label)}<br><small>${esc(row.start_date)} – ${esc(row.end_date)}</small></td><td>${n(row.actual_kwh)}<br><small>Known meter subtotal ${n(row.actual_known_kwh)} kWh (${row.actual_known_days??0} days; includes eligible actual)${reasons?`<br>Strict exclusions: ${esc(reasons)}`:''}</small></td><td>${n(row.weather_kwh)}</td><td>${n(row.climate_kwh)}</td><td>${n(row.projected_kwh)}</td><td>${n(row.forecast_heating_kwh)} / ${n(row.forecast_dhw_kwh)}</td><td>${n(row.forecast_heating_cop)} / ${n(row.forecast_dhw_cop)}</td><td>${n(row.pv_kwh)} / ${n(row.household_kwh)}</td><td>${esc(row.quality)} · ${row.missing_days} missing days for a complete projection</td><td>${version.original?`${n(version.original.period.projected_kwh)}<br><small>${esc(version.original.issued_at)}</small>`:'Unavailable'}</td><td>${version.latest?`${n(version.latest.period.projected_kwh)}<br><small>${esc(version.latest.issued_at)}</small>`:'Unavailable'}</td></tr>`;}).join('');
    const options=data.periods?.[horizon]||[];const selected=options.find(row=>row.start_date===this.forecastPeriodStart)||options.find(row=>row.start_date<=target&&target<=row.end_date)||options[0];
    const controls=`<h3>Forecast evolution and accuracy</h3><label>Target day <input class="forecast-target-date" type="date" value="${esc(this.forecastTargetDate||target)}"></label> <label>${esc(horizon)} period <select class="forecast-period-select">${options.map(row=>`<option value="${esc(row.start_date)}" ${row.start_date===selected?.start_date?'selected':''}>${esc(row.label)}</option>`).join('')}</select></label> <button class="forecast-evolution-load" ${selected?'':'disabled'}>Load evolution</button>${this.forecastEvolutionError?`<p role="alert">${esc(this.forecastEvolutionError)}</p>`:''}${this.forecastEvolution?this.forecastEvolutionView(this.forecastEvolution):''}`;
    return `<section class="card page-card"><h2>Energy forecast</h2><button class="forecast-refresh">Refresh forecast</button><p class="warning">${data.stale?'Stale cached forecast. ':''}${esc(data.weather_error||'Provisional, uncalibrated model.')} ${esc((data.limitations||[]).join(' · '))}</p><p>Forecast temperatures are distinct from measurements. DHW assumes 12 kWh thermal per local day and seasonal provisional COP; auxiliary electricity is not separately added. Missing evidence is unavailable.</p><div class="table-wrap"><table><thead><tr><th>Date</th><th>Outdoor avg/min/max °C</th><th>Flow °C</th><th>Heat kWh thermal</th><th>Heating COP</th><th>DHW COP</th><th>Heat kWh electric</th><th>DHW kWh electric</th><th>Total kWh electric</th><th>Quality</th></tr></thead><tbody>${rows}</tbody></table></div><h3>Period projections</h3><div>${['monthly','seasonal','yearly'].map(name=>`<button class="forecast-horizon" data-value="${name}" aria-pressed="${horizon===name}">${name}</button>`).join(' ')}</div><p>Climate scenario monthly temperatures °C: ${esc((data.climate_scenario_c||[]).join(', '))}. These illustrative assumptions are not long-range weather forecasts. Heating/DHW and COP columns cover forecast intervals only; measured category breakdown, PV and household forecasts are unavailable. Full totals require all dates. Known meter subtotals include eligible actual and are not additive; remaining meter boundaries may be unverified. Exclusion reason counts can overlap.</p>${data.period_error?`<p class="warning">${esc(data.period_error)}</p>`:''}<div class="table-wrap"><table><thead><tr><th>Period</th><th>Actual kWh</th><th>Weather kWh</th><th>Climate kWh</th><th>Projected kWh</th><th>Forecast heat / DHW kWh</th><th>Forecast heat / DHW COP</th><th>PV / house kWh</th><th>Coverage</th><th>First saved forecast</th><th>Latest saved forecast</th></tr></thead><tbody>${periodRows||'<tr><td colspan="11">Unavailable</td></tr>'}</tbody></table></div>${controls}<details><summary>Daily baselines for ${esc(target)}</summary><div class="table-wrap"><table><thead><tr><th>Issued local date</th><th>Issued at</th><th>Target kWh</th></tr></thead><tbody>${baselineRows||'<tr><td colspan="3">No saved baselines</td></tr>'}</tbody></table></div></details><details><summary>Saved forecast revisions</summary><ul>${history||'<li>Unavailable</li>'}</ul></details></section>`;
  }

  forecastEvolutionChart(entries, actual) {
    const available=entries.filter(item=>item.forecast_kwh!=null&&Number.isFinite(Number(item.forecast_kwh)));
    if(!available.length)return '<p>Forecast chart unavailable.</p>';
    const width=Math.max(300,entries.length*48+45),max=Math.max(1,...available.map(item=>Number(item.forecast_kwh)),...(actual==null?[]:[Number(actual)])),x=i=>30+(width-45)*(i+.5)/entries.length,y=value=>120-100*value/max;
    return `<div class="series-scroll"><svg viewBox="0 0 ${width} 145" style="width:${width}px;height:145px" role="img" aria-label="Forecast revisions and finalized actual electricity">${actual==null?'':`<line x1="25" x2="${width-5}" y1="${y(actual)}" y2="${y(actual)}" stroke="#218b4c" stroke-dasharray="4 3"><title>Final actual ${n(actual,3)} kWh</title></line>`}${entries.map((item,i)=>item.forecast_kwh==null?'':`<circle cx="${x(i)}" cy="${y(item.forecast_kwh)}" r="4" fill="#238ee8"><title>${esc(item.issuance_date||item.issued_at)}: ${n(item.forecast_kwh,3)} kWh</title></circle>`).join('')}<text x="25" y="137">Forecasts · blue; finalized actual · dashed green</text></svg></div>`;
  }

  forecastEvolutionView(data) {
    const daily=(data.daily_vintages||[]).map(row=>`<tr><td>D-${row.lead_days}</td><td>${esc(row.issuance_date)}</td><td>${esc(row.issued_at||'Unavailable')}</td><td>${n(row.forecast_kwh,3)}</td><td>${n(row.actual_kwh,3)}</td><td>${n(row.error_kwh,3)}</td><td>${esc(row.status)}</td></tr>`).join('');
    const metricRows=items=>(items||[]).map(row=>`<tr><td>${row.lead_days}</td><td>${row.samples}</td><td>${n(row.mae,3)}</td><td>${n(row.rmse,3)}</td><td>${n(row.bias,3)}</td></tr>`).join('')||'<tr><td colspan="5">Unavailable</td></tr>';
    const p=data.period||{},revisions=p.revisions||[],original=p.original?.period?.projected_kwh,latest=revisions.at(-1)?.forecast_kwh;
    const revisionRows=revisions.map(row=>`<tr><td>${esc(row.issued_at)}</td><td>${row.lead_days}</td><td>${n(row.forecast_kwh,3)}</td><td>${n(row.error_kwh,3)}</td><td>${row.source_verified?'matched':'source unverified'}</td></tr>`).join('');
    return `<h4>Daily baseline vintages · ${esc(data.target_date)}</h4><p>Baselines only; intraday nowcasts are separate. Missing or source-unverified vintages cannot contribute to errors.</p>${this.forecastEvolutionChart(data.daily_vintages||[],data.daily_actual_kwh)}<div class="table-wrap"><table><thead><tr><th>Lead</th><th>Issue date</th><th>Issued at</th><th>Forecast kWh</th><th>Final actual kWh</th><th>Error kWh</th><th>Evidence</th></tr></thead><tbody>${daily}</tbody></table></div><h4>Daily accuracy · finalized targets over last 90 days</h4>${data.baselines_truncated?'<p class="warning">Baseline results truncated; accuracy unavailable.</p>':''}<div class="table-wrap"><table><thead><tr><th>Lead days</th><th>Samples</th><th>MAE kWh</th><th>RMSE kWh</th><th>Bias kWh</th></tr></thead><tbody>${metricRows(data.daily_accuracy)}</tbody></table></div><h4>${esc(p.horizon)} period · ${esc(p.start_date)} – ${esc(p.end_date)}</h4><p>Original ${n(original,3)} kWh · latest ${n(latest,3)} kWh · actual known to date ${n(p.actual_to_date_kwh,3)} kWh (${p.missing_actual_days||0} missing completed days; current day ${esc(p.current_day_actual_status)})${p.actual_cutoff_utc?` through ${esc(p.actual_cutoff_utc)}`:''} · finalized actual ${n(p.final_actual_kwh,3)} kWh. Error = forecast − actual.</p>${p.revisions_truncated?'<p class="warning">Revision list is bounded; intermediate revisions omitted and accuracy unavailable.</p>':''}${this.forecastEvolutionChart(revisions,p.final_actual_kwh)}<div class="table-wrap"><table><thead><tr><th>Issued at</th><th>Lead days</th><th>Forecast kWh</th><th>Error kWh</th><th>Source</th></tr></thead><tbody>${revisionRows||'<tr><td colspan="5">No saved revisions.</td></tr>'}</tbody></table></div><h4>${esc(p.horizon)} accuracy for this exact target</h4><div class="table-wrap"><table><thead><tr><th>Lead days</th><th>Samples</th><th>MAE kWh</th><th>RMSE kWh</th><th>Bias kWh</th></tr></thead><tbody>${metricRows(p.accuracy)}</tbody></table></div>`;
  }

  async loadEnergyForecast() {
    try {this.energyForecast=await this._hass.callWS({type:'home_energy_intelligence/energy_forecast'});this.forecastError=null;}
    catch(error){this.forecastError=String(error?.message||error);}
    this.render();
  }

  render() {
    this.shadowRoot.innerHTML = `<style>${HomeEnergyIntelligencePanel.styles}</style>
      <main><header><div class="brand"><ha-icon icon="mdi:home-lightning-bolt-outline"></ha-icon><div><h1>Home Energy Intelligence</h1><p>Whole-house energy analytics and forecasting</p></div></div>
      <div class="connection"><i></i><div><b>${this.latest || this.settings?.configured ? "Connected" : "Setup required"}</b><span>${this.latest ? `Live partial ${esc(this.latest.local_date)}` : "No completed hourly interval yet"}</span></div></div></header>
      ${this.tabs()}<div class="content">${this.content()}</div><div class="chart-detail" role="status" hidden></div></main>`;
    const chartDetail=this.shadowRoot.querySelector(".chart-detail");
    this.shadowRoot.querySelectorAll("svg rect, svg circle").forEach(mark=>{
      const title=mark.querySelector("title");if(!title)return;
      mark.setAttribute("tabindex","0");mark.setAttribute("aria-label",title.textContent);
      const show=()=>{const bounds=mark.getBoundingClientRect();chartDetail.textContent=title.textContent;chartDetail.hidden=false;chartDetail.style.left=`${Math.max(8,Math.min(window.innerWidth-240,bounds.left))}px`;chartDetail.style.top=`${Math.max(8,bounds.top-58)}px`;};
      const hide=()=>{chartDetail.hidden=true;};
      mark.addEventListener("pointerenter",show);mark.addEventListener("pointerleave",hide);mark.addEventListener("focus",show);mark.addEventListener("blur",hide);mark.addEventListener("click",show);
    });
    this.shadowRoot.querySelectorAll("[data-tab]").forEach((button) => button.addEventListener("click", () => { this.active = button.dataset.tab; this.render(); if(this.active==="settings"&&this.settings?.configured)this.refreshElectricityRecoveryStatus(); if(this.active==="cop"&&!this.copSimpleData)this.loadCopSimple(); if(this.active==="forecasts"&&!this.energyForecast)this.loadEnergyForecast(); }));
    this.shadowRoot.querySelector('.forecast-refresh')?.addEventListener('click',()=>this.loadEnergyForecast());
    this.shadowRoot.querySelectorAll('.forecast-horizon').forEach(button=>button.addEventListener('click',()=>{this.forecastHorizon=button.dataset.value;this.forecastPeriodStart=null;this.forecastEvolution=null;this.render();}));
    this.shadowRoot.querySelector('.forecast-target-date')?.addEventListener('change',event=>{this.forecastTargetDate=event.target.value;this.forecastEvolution=null;this.render();});
    this.shadowRoot.querySelector('.forecast-period-select')?.addEventListener('change',event=>{this.forecastPeriodStart=event.target.value;this.forecastEvolution=null;this.render();});
    this.shadowRoot.querySelector('.forecast-evolution-load')?.addEventListener('click',async()=>{try{this.forecastEvolution=await this._hass.callWS({type:'home_energy_intelligence/forecast_evolution',target_date:this.forecastTargetDate||this.energyForecast?.days?.[0]?.date,horizon:this.forecastHorizon||'monthly',period_start:this.shadowRoot.querySelector('.forecast-period-select')?.value});this.forecastEvolutionError=null;}catch(error){this.forecastEvolution=null;this.forecastEvolutionError=String(error?.message||error);}this.render();});
    this.shadowRoot.querySelectorAll('.cop-report-mode').forEach(button=>button.addEventListener('click',()=>{this.copReportMode=button.dataset.value;this.render();}));
    this.shadowRoot.querySelectorAll('.cop-report-source').forEach(button=>button.addEventListener('click',()=>{this.copReportSource=button.dataset.value;this.render();}));
    this.shadowRoot.querySelector('.cop-advanced')?.addEventListener('toggle',event=>{this.copAdvancedOpen=event.target.open;});
    this.shadowRoot.querySelector(".refresh")?.addEventListener("click", () => this.refreshNow());
    this.shadowRoot.querySelector(".csv")?.addEventListener("click", () => this.exportCsv());
    this.shadowRoot.querySelector(".reconstruction-file")?.addEventListener("change", async event => {const file=event.target.files?.[0];if(!file)return;try{if(file.size>131072)throw new Error("CSV exceeds the 128 KiB limit");const bytes=new Uint8Array(await file.arrayBuffer());let binary='';for(const byte of bytes)binary+=String.fromCharCode(byte);this.siteReconstruction=await this._hass.callWS({type:"home_energy_intelligence/site_reconstruction_preview",csv:new TextDecoder('utf-8',{fatal:true}).decode(bytes)});this.reconstructionBytes=btoa(binary);this.reconstructionError=null;}catch(error){this.reconstructionBytes=null;this.reconstructionError=String(error?.message||error);}this.render();});
    this.shadowRoot.querySelector(".reconstruction-save")?.addEventListener("click",async()=>{try{this.siteReconstruction=await this._hass.callWS({type:"home_energy_intelligence/site_reconstruction_save",csv_base64:this.reconstructionBytes});this.reconstructionBytes=null;this.reconstructionError=null;}catch(error){this.reconstructionError=String(error?.message||error);}this.render();});
    this.shadowRoot.querySelector(".reconstruction-remove")?.addEventListener("click",async()=>{try{await this._hass.callWS({type:"home_energy_intelligence/site_reconstruction_remove"});this.siteReconstruction=null;this.reconstructionBytes=null;this.reconstructionError=null;}catch(error){this.reconstructionError=String(error?.message||error);}this.render();});
    this.shadowRoot.querySelector(".reconstruction-csv")?.addEventListener("click",()=>this.exportReconstructionCsv());
    this.shadowRoot.querySelector(".apply-period")?.addEventListener("click", () => { this.historyOffset=0; this.loadPeriod(); });
    this.shadowRoot.querySelector(".period-select")?.addEventListener("change", (event) => { this.historyPreset=event.target.value; this.render(); });
    this.shadowRoot.querySelector(".older-month")?.addEventListener("input", (event) => { this.historyOlderMonth=event.target.value; });
    this.shadowRoot.querySelector(".start-date")?.addEventListener("input", (event) => { this.historyStart=event.target.value; });
    this.shadowRoot.querySelector(".end-date")?.addEventListener("input", (event) => { this.historyEnd=event.target.value; });
    this.shadowRoot.querySelector(".next")?.addEventListener("click", () => { this.historyOffset += 90; this.loadPeriod(); });
    this.shadowRoot.querySelector(".previous")?.addEventListener("click", () => { this.historyOffset = Math.max(0, this.historyOffset - 90); this.loadPeriod(); });
    this.shadowRoot.querySelector(".temperature-diagnostics")?.addEventListener("click", () => this.loadTemperatureDiagnostics());
    this.shadowRoot.querySelector(".temperature-start")?.addEventListener("input", (event) => { this.temperatureRecoveryStart=event.target.value; });
    this.shadowRoot.querySelector(".temperature-end")?.addEventListener("input", (event) => { this.temperatureRecoveryEnd=event.target.value; });
    this.shadowRoot.querySelector(".temperature-attest")?.addEventListener("change", (event) => { this.temperatureRecoveryAttest=event.target.checked; });
    this.shadowRoot.querySelector(".historical-evidence-only")?.addEventListener("change", (event) => { this.historicalEvidenceOnly=event.target.checked; });
    this.shadowRoot.querySelector(".temperature-repair")?.addEventListener("click", () => this.repairTemperatureHistory());
    this.shadowRoot.querySelector(".temperature-backfill-preview")?.addEventListener("click", () => this.startTemperatureBackfill(true));
    this.shadowRoot.querySelector(".temperature-backfill-start")?.addEventListener("click", () => this.startTemperatureBackfill(false));
    this.shadowRoot.querySelector(".temperature-backfill-cancel")?.addEventListener("click", () => this.cancelTemperatureBackfill());
    this.shadowRoot.querySelector(".historical-energy-preview")?.addEventListener("click", () => this.previewHistoricalEnergy());
    this.shadowRoot.querySelector(".evidence-export")?.addEventListener("click", () => this.downloadEcodanEvidence());
    this.shadowRoot.querySelector(".increment-trace-export")?.addEventListener("click", () => this.downloadEcodanEvidence(true));
    this.shadowRoot.querySelector(".persisted-daily-allocation")?.addEventListener("click", () => this.downloadPersistedDailyAllocation());
    this.shadowRoot.querySelector(".checkpoint-replay")?.addEventListener("click", () => this.downloadCheckpointReplay());
    this.shadowRoot.querySelector(".live-mode-export")?.addEventListener("click", () => this.downloadLiveModeEvidence());
    this.shadowRoot.querySelector(".electricity-recovery-start")?.addEventListener("click", () => this.startElectricityRecovery());
    this.shadowRoot.querySelector(".electricity-recovery-cancel")?.addEventListener("click", () => this.cancelElectricityRecovery());
    this.shadowRoot.querySelector(".thermal-form")?.addEventListener("submit", (event) => this.saveThermalReading(event));
    this.shadowRoot.querySelectorAll(".thermal-edit").forEach((button)=>button.addEventListener("click",()=>{this.thermalEdit=(this.thermalLedger?.readings||[]).find((row)=>row.id===Number(button.dataset.id))||null;this.render();}));
    this.shadowRoot.querySelectorAll(".thermal-delete").forEach((button)=>button.addEventListener("click",()=>this.deleteThermalReading(Number(button.dataset.id))));
    this.shadowRoot.querySelector(".thermal-backfill")?.addEventListener("click",()=>this.backfillThermalReadings());
    this.shadowRoot.querySelector(".monthly-apply")?.addEventListener("click",()=>{this.monthlyEndMonth=this.shadowRoot.querySelector(".monthly-end")?.value||this.monthlyEndMonth;this.loadMonthly();});
    this.shadowRoot.querySelector(".heating-axis")?.addEventListener("change",(event)=>{this.heatingIntensity=event.target.value==="intensity";this.render();});
    this.shadowRoot.querySelector(".heating-trend")?.addEventListener("change",(event)=>{this.heatingTrendVisible=event.target.checked;this.render();});
    this.shadowRoot.querySelector(".profile-normalize")?.addEventListener("change",(event)=>{this.monthlyProfileNormalized=event.target.checked;this.render();});
    this.shadowRoot.querySelector(".profile-csv")?.addEventListener("click",()=>this.exportHouseProfile());
    this.shadowRoot.querySelectorAll(".monthly-metric").forEach((checkbox)=>checkbox.addEventListener("change",()=>{this.monthlyMetricIds=[...this.shadowRoot.querySelectorAll(".monthly-metric:checked")].map((item)=>item.value);this.render();}));
    this.shadowRoot.querySelector(".monthly-csv")?.addEventListener("click",()=>this.exportMonthlyCsv());
    this.shadowRoot.querySelector(".monthly-csv-all")?.addEventListener("click",()=>this.exportMonthlyCsv(true));
    this.shadowRoot.querySelector(".monthly-select-all")?.addEventListener("click",()=>{this.monthlyMetricIds=(this.monthlyReport?.metric_catalog||[]).map(item=>item.id);this.render();});
    this.shadowRoot.querySelector(".monthly-clear-all")?.addEventListener("click",()=>{this.monthlyMetricIds=[];this.render();});
    this.shadowRoot.querySelector(".monthly-form")?.addEventListener("submit",(event)=>this.saveMonthlySnapshot(event));
    this.shadowRoot.querySelector(".ftc-form")?.addEventListener("submit",event=>this.saveFtcMonthly(event));
    this.shadowRoot.querySelectorAll(".ftc-edit").forEach(button=>button.addEventListener("click",()=>{this.ftcEdit=(this.monthlyLedger?.snapshots||[]).find(row=>row.id===Number(button.dataset.id))||null;this.ftcError=null;this.render();}));
    this.shadowRoot.querySelectorAll(".ftc-delete").forEach(button=>button.addEventListener("click",()=>this.deleteFtcMonthly(Number(button.dataset.id))));
    this.shadowRoot.querySelectorAll(".monthly-edit").forEach((button)=>button.addEventListener("click",()=>{this.monthlyEdit=(this.monthlyLedger?.snapshots||[]).find((row)=>row.id===Number(button.dataset.id))||null;this.render();}));
    this.shadowRoot.querySelectorAll(".monthly-delete").forEach((button)=>button.addEventListener("click",()=>this.deleteMonthlySnapshot(Number(button.dataset.id))));
    this.shadowRoot.querySelector(".analysis-mode")?.addEventListener("change",(event)=>{this.analysisMode=event.target.value;});
    this.shadowRoot.querySelector(".analysis-period")?.addEventListener("change",(event)=>{this.analysisPeriod=event.target.value;});
    this.shadowRoot.querySelector(".analysis-load")?.addEventListener("click",()=>this.loadTemperatureCopAnalysis());
    this.shadowRoot.querySelector(".analysis-low")?.addEventListener("input",(event)=>{this.analysisLower=Number(event.target.value);this.render();});
    this.shadowRoot.querySelector(".analysis-high")?.addEventListener("input",(event)=>{this.analysisUpper=Number(event.target.value);this.render();});
    this.shadowRoot.querySelector(".analysis-reset")?.addEventListener("click",()=>{this.analysisLower=0;this.analysisUpper=5;this.render();});
    this.shadowRoot.querySelectorAll(".analysis-metric").forEach((item)=>item.addEventListener("change",()=>{this.analysisMetrics=[...this.shadowRoot.querySelectorAll(".analysis-metric:checked")].map((selected)=>selected.value);this.render();}));
    this.shadowRoot.querySelector(".analysis-export")?.addEventListener("click",()=>this.exportTemperatureCopAnalysis());
  }

  exportHouseProfile() {
    const rows=this.monthlyReport?.rows||[],area=Number(this.overviewData?.floor_area_m2);
    const outdoorRows=this.profileOutdoorRows||[];
    const fields=[["month","configured_area_m2","outdoor_mean_c","outdoor_coverage_percent","ecodan_heating_kwh","ecodan_provisional_heating_kwh","ac_heating_kwh","house_heating_kwh","house_heating_kwh_m2","ecodan_heating_thermal_kwh","heating_thermal_kwh_m2","dhw_shelly_kwh","dhw_provisional_kwh","dhw_vendor_kwh","dhw_thermal_kwh","ac_cooling_kwh","dhw_vendor_cop","dhw_provisional_cop","dhw_primary_cop","recovered_ac_meter_kwh","recovered_ac_unknown_kwh","recovered_reference_ecodan_meter_kwh","recovered_reference_ecodan_assumed_heating_kwh","recovered_reference_ecodan_dhw_kwh","recovered_reference_ecodan_unknown_kwh","recovered_reference_ac_meter_kwh","recovered_reference_ac_selected_heating_kwh","recovered_reference_ac_selected_cooling_kwh","recovered_reference_ac_unknown_kwh","recovered_reference_evidence","recovered_excluded","quality","snapshot_status"]];
    fields[0].push("household_electricity_kwh","allocation_evidence_status","energy_period_start_utc","energy_period_end_utc","available_daily_dates","period_coverage","electricity_source");
    for(const row of rows){const complete=this.monthlyProfileComplete(row);const get=(key)=>this.monthlyProfileClassified(row,key);const heat=get("whole_house_heating_electricity_kwh"),thermal=row.heating_thermal_kwh,outdoor=outdoorRows.find((item)=>item.key===row.month);fields.push([row.month,area>0?area:null,outdoor?.mean,outdoor?.coverage,get("ecodan_heating_electricity_kwh"),row.provisional_shelly_heating_electricity_kwh,get("ac_heating_electricity_kwh"),heat,heat!=null&&area>0?heat/area:null,thermal,thermal!=null&&area>0?thermal/area:null,get("ecodan_dhw_electricity_kwh"),row.provisional_shelly_dhw_electricity_kwh,row.vendor_dhw_electricity_kwh,row.dhw_thermal_kwh,get("ac_cooling_electricity_kwh"),row.vendor_dhw_cop,row.provisional_shelly_dhw_cop,row.primary_dhw_cop,row.recovered_ac_meter_kwh,row.recovered_ac_unknown_kwh,row.recovered_reference_ecodan_meter_kwh,row.recovered_reference_ecodan_assumed_heating_kwh,row.recovered_reference_ecodan_dhw_kwh,row.recovered_reference_ecodan_unknown_kwh,row.recovered_reference_ac_meter_kwh,row.recovered_reference_ac_selected_heating_kwh,row.recovered_reference_ac_selected_cooling_kwh,row.recovered_reference_ac_unknown_kwh,JSON.stringify(row.recovered_metric_evidence||{}),JSON.stringify(row.recovered_excluded||[]),row.quality,row.snapshot_status,row.household_electricity_kwh,complete?"complete":"partial known subtotal",row.energy_period_start_utc,row.energy_period_end_utc,JSON.stringify(row.available_daily_dates||[]),JSON.stringify(row.period_coverage||{}),row.source?.electricity]);}
    fields[0].push("selected_period_start","selected_period_end","selected_period_cutoff_utc","selected_period_household_kwh","selected_period_ecodan_heating_kwh","selected_period_dhw_kwh","selected_period_ac_heating_kwh","selected_period_coverage","selected_period_quality","selected_period_source");
    const statusIndex=fields[0].indexOf("allocation_evidence_status"),period=this.selectedPeriod||{},selected=this.selectedRecord()||{},energy=selected.energy||{};
    for(const values of fields.slice(1)){
      if([4,6,7,11,15].every(index=>values[index]==null))values[statusIndex]="unavailable";
      const applies=period.start_date===`${values[0]}-01`&&String(period.end_date||"").slice(0,7)===values[0];
      const hp=addNullable(energy.confirmed_heat_pump_heating_kwh,energy.assumed_heat_pump_heating_kwh)??addNullable(energy.known_confirmed_heat_pump_heating_kwh,energy.known_assumed_heat_pump_heating_kwh);
      const ac=(energy.equipment||[]).filter(item=>item.kind==="air_conditioner");
      const acKnown=ac.some(item=>[item.known_confirmed_heating_kwh,item.known_selected_heating_kwh,item.known_estimated_heating_kwh].some(value=>value!=null))?ac.reduce((sum,item)=>sum+Number(item.known_confirmed_heating_kwh||0)+Number(item.known_selected_heating_kwh||0)+Number(item.known_estimated_heating_kwh||0),0):null;
      values.push(...(applies?[period.start_date,period.end_date,selected.cutoff_utc||selected.period_end_utc,energy.household_kwh??energy.known_household_kwh??selected.known_household_kwh,hp,energy.dhw_kwh??energy.known_dhw_kwh,acKnown,JSON.stringify(selected.period_coverage||this.historyCoverage||{}),selected.quality||"unavailable","history summary: stored daily records; provisional hourly day when applicable"]:Array(10).fill(null)));
    }
    const csv=fields.map((row)=>row.map((v)=>`"${String(v??"").replaceAll('"','""')}"`).join(",")).join("\r\n"),link=document.createElement("a");link.href=URL.createObjectURL(new Blob([csv],{type:"text/csv"}));link.download="whole-house-monthly-energy.csv";link.click();URL.revokeObjectURL(link.href);
  }

  exportTemperatureCopAnalysis() {
    if(!this.analysisData)return;
    const metrics=["vendor_heating_cop","vendor_dhw_cop","vendor_combined_cop","provisional_shelly_heating_cop","provisional_shelly_dhw_cop","provisional_shelly_combined_cop","primary_heating_cop","primary_dhw_cop","primary_combined_cop"];
    const rows=this.temperatureCopRows(),data=this.analysisData;
    const fields=[["period","source","raw_min_c","adjusted_min_c","mean_c","adjusted_max_c","raw_max_c","lower_exclusion_percent","upper_exclusion_percent","coverage_percent","valid_seconds","expected_seconds","percentile_evidence","temperature_quality",...metrics,"cop_quality"]];
    for(const row of rows)fields.push([row.key,data.source.entity_id||data.source.source_id,row.min,row.low,row.mean,row.high,row.max,this.analysisLower,this.analysisUpper,row.coverage,row.valid,row.expected,row.percentileAvailable?"duration-weighted hourly means":"unavailable",row.valid===0?"missing":row.valid<row.expected?"partial":row.qualities.includes("filtered")?"filtered":"complete",...(data.mode==="year"?metrics.map((id)=>row.cop?.[id]):metrics.map(()=>null)),data.mode==="year"?row.cop?.provisional_cop_quality:null]);
    if(data.mode==="month")fields.push([data.period,data.source.entity_id||data.source.source_id,...Array(12).fill(null),...metrics.map((id)=>data.cop.rows[0]?.[id]),data.cop.rows[0]?.provisional_cop_quality]);
    const csv=fields.map((row)=>row.map((value)=>`"${String(value??"").replaceAll('"','""')}"`).join(",")).join("\r\n");
    const link=document.createElement("a");link.href=URL.createObjectURL(new Blob([csv],{type:"text/csv"}));link.download=`temperature-cop-${data.period}.csv`;link.click();URL.revokeObjectURL(link.href);
  }

  async loadPeriod() {
    this.historyPreset = this.shadowRoot.querySelector(".period-select")?.value || "today";
    this.historyStart = this.shadowRoot.querySelector(".start-date")?.value || null;
    this.historyEnd = this.shadowRoot.querySelector(".end-date")?.value || null;
    this.historyOlderMonth = this.shadowRoot.querySelector(".older-month")?.value || null;
    try {
      const response = await this._hass.callWS(this.historyRequest());
      if ((response.total || 0) > 0 && !response.records?.length && this.historyOffset > 0) {
        this.historyOffset=Math.floor(((response.total||1)-1)/90)*90;
        return this.loadPeriod();
      }
      this.history = response.records || []; this.historySummary = response.summary; this.siteRecoveryStatus = response.site_recovery_status;
      this.historyTotal = response.total || 0;
      this.historyCoverage = response.period_coverage;
      this.responseProfileData = response.response_profile;
      this.selectedPeriod = response.selected_period;
      await this.loadTemperatureTimeline(response, this.overviewData, false);
      try { await this.loadV02(response, false); this.refreshError=null; }
      catch (error) { this.v02Report=null; this.refreshError=`Optional thermal report: ${error?.message || String(error)}`; }
      this.render();
    } catch(error) { this.refreshError=error?.message || String(error); this.render(); }
  }

  async saveThermalReading(event) {
    event.preventDefault();const form=new FormData(event.currentTarget);const payload={type:"home_energy_intelligence/save_thermal_reading"};
    for(const [key,value] of form.entries()){if(value!=="")payload[key]=["reading_id","fold"].includes(key)?Number(value):value;}
    try{await this._hass.callWS(payload);this.thermalEdit=null;await this.loadV02(null,false);this.refreshError=null;this.render();}
    catch(error){this.refreshError=error?.message||String(error);this.render();}
  }

  async deleteThermalReading(readingId) {
    if(!window.confirm("Delete this cumulative reading? The deletion remains in the audit ledger."))return;
    try{await this._hass.callWS({type:"home_energy_intelligence/delete_thermal_reading",reading_id:readingId});this.thermalEdit=null;await this.loadV02(null,false);this.refreshError=null;this.render();}
    catch(error){this.refreshError=error?.message||String(error);this.render();}
  }

  async backfillThermalReadings() {
    const period=this.selectedPeriod;if(!period?.start_date||!period?.end_date)return;
    try{const result=await this._hass.callWS({type:"home_energy_intelligence/backfill_thermal_readings",start_date:period.start_date,end_date:period.end_date});this.refreshError=`Thermal backfill processed ${result.processed_days} day(s), added ${result.new_readings} reading(s), ${result.error_count} error(s).`;await this.loadV02(null,false);this.render();}
    catch(error){this.refreshError=error?.message||String(error);this.render();}
  }

  async saveFtcMonthly(event) {
    event.preventDefault(); const form=new FormData(event.currentTarget), values=Object.fromEntries(form.entries());
    this.ftcEdit={...values,id:values.snapshot_id?Number(values.snapshot_id):null}; this.ftcError=null; this.ftcNotice=null;
    try {
      const match=/^(\d{4})-(\d{2})$/.exec(values.report_month||""); if(!match)throw new Error("Select a valid calendar month");
      let year=Number(match[1]),month=Number(match[2]);if(year<1||month<1||month>12||(year===9999&&month===12))throw new Error("Select a valid calendar month");
      if(++month>12){month=1;year++;}const next=`${String(year).padStart(4,"0")}-${String(month).padStart(2,"0")}-01`;
      const payload={type:"home_energy_intelligence/save_monthly_ecodan_snapshot",entry_kind:"vendor_monthly_manual",unit:"kWh",cutoff_local_date:next};
      for(const [key,value] of Object.entries(values))if(value!=="")payload[key]=key==="snapshot_id"?Number(value):value;
      const result=await this._hass.callWS(payload); this.ftcEdit=null;
      const duplicate=result.possible_cumulative_duplicates||[];
      this.ftcNotice=duplicate.length?"Saved. Warning: matching cumulative readings exist; review and correct them manually in Measured cumulative Ecodan generation readings. No records were changed.":"Monthly FTC totals saved.";
      await this.loadMonthly(false); if(this.active==='cop')await this.loadCopSimple(); this.render();
    } catch(error) {this.ftcError=error?.message||String(error);this.render();}
  }

  async deleteFtcMonthly(id) {
    if(!window.confirm("Delete these monthly FTC totals? The deletion remains in the audit ledger."))return;
    try {await this._hass.callWS({type:"home_energy_intelligence/delete_monthly_ecodan_snapshot",snapshot_id:id});this.ftcEdit=null;this.ftcError=null;this.ftcNotice="Monthly FTC totals deleted.";await this.loadMonthly(false);if(this.active==='cop')await this.loadCopSimple();this.render();}
    catch(error){this.ftcError=error?.message||String(error);this.render();}
  }

  async saveMonthlySnapshot(event) {
    event.preventDefault();const form=new FormData(event.currentTarget);const payload={type:"home_energy_intelligence/save_monthly_ecodan_snapshot"};
    for(const [key,value] of form.entries()){if(value!=="")payload[key]=["snapshot_id","fold"].includes(key)?Number(value):value;}
    try{await this._hass.callWS(payload);this.monthlyEdit=null;await this.loadMonthly(false);this.refreshError=null;if(this.active==='cop')await this.loadCopSimple();this.render();}
    catch(error){this.refreshError=error?.message||String(error);this.render();}
  }

  async deleteMonthlySnapshot(snapshotId) {
    if(!window.confirm("Delete this monthly snapshot? The deletion remains in the audit ledger."))return;
    try{await this._hass.callWS({type:"home_energy_intelligence/delete_monthly_ecodan_snapshot",snapshot_id:snapshotId});this.monthlyEdit=null;await this.loadMonthly(false);this.refreshError=null;if(this.active==='cop')await this.loadCopSimple();this.render();}
    catch(error){this.refreshError=error?.message||String(error);this.render();}
  }

  async exportMonthlyCsv(all=false) {
    const metrics=all?(this.monthlyReport?.metric_catalog||[]).map(item=>item.id):(this.monthlyMetricIds||[]);
    if(!metrics.length){this.monthlyCsvError=all?"Monthly metrics are unavailable. Load the report first.":"Select at least one metric.";this.render();return;}
    try{const response=await this._hass.callWS({type:"home_energy_intelligence/monthly_report_csv",end_month:this.monthlyEndMonth,count:13,metric_ids:metrics});const link=document.createElement("a");link.href=URL.createObjectURL(new Blob([response.csv],{type:"text/csv"}));link.download=response.filename;link.click();URL.revokeObjectURL(link.href);this.monthlyCsvError=null;this.render();}
    catch(error){this.monthlyCsvError=error?.message||String(error);this.render();}
  }

  async refreshNow() {
    try { await this._hass.callWS({type:"home_energy_intelligence/refresh"}); this.refreshError=null; await this.load(); }
    catch(error) { this.refreshError=error?.message || String(error); if(this.overviewData)this.overviewData.stale=true; this.loading=false; this.render(); }
  }

  async loadTemperatureDiagnostics() {
    const range=this.temperatureRecoveryRange();
    try { this.temperatureDiagnostics=await this._hass.callWS({type:"home_energy_intelligence/temperature_diagnostics",...range});this.refreshError=null;this.render(); }
    catch(error){this.refreshError=error?.message||String(error);this.render();}
  }

  async previewHistoricalEnergy() {
    const range=this.temperatureRecoveryRange();
    const attest=Boolean(this.shadowRoot.querySelector(".temperature-attest")?.checked);
    const evidenceOnly=Boolean(this.shadowRoot.querySelector(".historical-evidence-only")?.checked);
    this.temperatureRecoveryStart=range.start_date;this.temperatureRecoveryEnd=range.end_date;this.temperatureRecoveryAttest=attest;
    this.historicalEvidenceOnly=evidenceOnly;
    this.historicalEnergyPreview=null;this.historicalPreviewStatus={state:"loading"};this.render();
    try {this.historicalEnergyPreview=await this._hass.callWS({type:"home_energy_intelligence/historical_energy_preview",...range,attest_current_mapping:attest,evidence_only:evidenceOnly,include_recovery_plan:true});this.historicalPreviewStatus={state:"success"};this.refreshError=null;}
    catch(error){this.historicalPreviewStatus={state:"error",code:error?.code??error?.error?.code,message:error?.message??error?.error?.message??String(error)};}
    this.render();
  }

  async startElectricityRecovery() {
    if(!window.confirm("Start provisional historical electricity recovery for the previewed range?"))return;
    try {const result=await this._hass.callWS({type:"home_energy_intelligence/electricity_recovery_start",...this.temperatureRecoveryRange(),evidence_only:this.historicalEvidenceOnly,attest_current_mapping:this.temperatureRecoveryAttest,preview_confirmed:true});this.historicalEnergyPreview=null;await this.pollElectricityRecovery(result.job_id);}
    catch(error){this.historicalPreviewStatus={state:"error",code:error?.code,message:error?.message||String(error)};this.render();}
  }
  async pollElectricityRecovery(id) {
    try {window.clearTimeout(this.electricityRecoveryTimer);const previous=this.electricityRecoveryJob?.status;this.electricityRecoveryJob=await this._hass.callWS({type:"home_energy_intelligence/electricity_recovery_status",job_id:id});if(this.electricityRecoveryJob.status==="completed"&&previous!=="completed")await this.loadMonthly(false);this.render();if(["queued","running"].includes(this.electricityRecoveryJob.status))this.electricityRecoveryTimer=window.setTimeout(()=>this.pollElectricityRecovery(id),1500);}
    catch(error){this.historicalPreviewStatus={state:"error",code:error?.code,message:error?.message||String(error)};this.render();}
  }
  async refreshElectricityRecoveryStatus() {
    try {const job=await this._hass.callWS({type:"home_energy_intelligence/electricity_recovery_status"});if(job)await this.pollElectricityRecovery(job.id);}
    catch(error){this.historicalPreviewStatus={state:"error",code:error?.code,message:error?.message||String(error)};this.render();}
  }
  async cancelElectricityRecovery() {
    try {await this._hass.callWS({type:"home_energy_intelligence/electricity_recovery_cancel",job_id:this.electricityRecoveryJob.id});await this.pollElectricityRecovery(this.electricityRecoveryJob.id);}
    catch(error){this.historicalPreviewStatus={state:"error",code:error?.code,message:error?.message||String(error)};this.render();}
  }

  async repairTemperatureHistory() {
    const range=this.temperatureRecoveryRange();
    try { this.temperatureRepairResult=await this._hass.callWS({type:"home_energy_intelligence/reprocess_temperature_history",...range});this.temperatureDiagnostics=null;await this.load(false);await this.loadTemperatureDiagnostics(); }
    catch(error){this.refreshError=error?.message||String(error);this.render();}
  }

  temperatureRecoveryRange() {
    return {
      start_date:this.shadowRoot.querySelector(".temperature-start")?.value,
      end_date:this.shadowRoot.querySelector(".temperature-end")?.value,
    };
  }

  async startTemperatureBackfill(dryRun) {
    const range=this.temperatureRecoveryRange();
    const attest=Boolean(this.shadowRoot.querySelector(".temperature-attest")?.checked);
    try {
      this.temperatureBackfillJob=await this._hass.callWS({
        type:`home_energy_intelligence/temperature_backfill_${dryRun?"preview":"start"}`,
        ...range,attest_current_mapping:attest,
      });
      try {window.sessionStorage?.setItem("hei_temperature_backfill_job",String(this.temperatureBackfillJob.job_id));} catch (_) { /* Polling continues without browser storage. */ }
      this.refreshError=null;this.render();this.pollTemperatureBackfill();
    } catch(error){this.refreshError=error?.message||String(error);this.render();}
  }

  async pollTemperatureBackfill() {
    const jobId=this.temperatureBackfillJob?.job_id??this.temperatureBackfillJob?.id;
    if(!jobId)return;
    try {
      const job=await this._hass.callWS({type:"home_energy_intelligence/temperature_backfill_status",job_id:jobId});
      this.temperatureBackfillJob={...job,job_id:job.job_id??job.id??jobId};this.refreshError=null;this.render();
      if(["queued","running","interrupted"].includes(job.status)){
        this.temperatureBackfillPolling=window.setTimeout(()=>this.pollTemperatureBackfill(),1000);
      }else{
        this.temperatureDiagnostics=null;await this.load(false);await this.loadTemperatureDiagnostics();
      }
    }catch(error){this.refreshError=error?.message||String(error);this.render();}
  }

  async cancelTemperatureBackfill() {
    const jobId=this.temperatureBackfillJob?.job_id??this.temperatureBackfillJob?.id;
    if(!jobId)return;
    try { const job=await this._hass.callWS({type:"home_energy_intelligence/temperature_backfill_cancel",job_id:jobId});this.temperatureBackfillJob={...job,job_id:job.job_id??job.id??jobId};this.render(); }
    catch(error){this.refreshError=error?.message||String(error);this.render();}
  }

  async exportCsv() {
    const response = await this._hass.callWS({type:"home_energy_intelligence/history_csv",
      ...(this.selectedPeriod?.start_date?{start_date:this.selectedPeriod.start_date}:{}),
      ...(this.selectedPeriod?.end_date?{end_date:this.selectedPeriod.end_date}:{}),
      ...(this.historyPreset==="today"&&this.overviewData?.cutoff_utc?{cutoff_utc:this.overviewData.cutoff_utc}:{})});
    const link = document.createElement("a"); link.href = URL.createObjectURL(new Blob([response.csv], {type:"text/csv"})); link.download = response.filename; link.click(); URL.revokeObjectURL(link.href);
  }

  static styles = `
    .cop-report-mode,.cop-report-source{border:1px solid var(--divider-color,#dbe4ee);background:var(--card-background-color,#fff);color:var(--primary-text-color,#17233b);padding:10px 14px;min-height:44px;cursor:pointer}.cop-report-mode[aria-pressed=true],.cop-report-source[aria-pressed=true]{background:var(--primary-color,#0785db);color:white}.cop-advanced>summary{cursor:pointer;padding:14px;font-weight:600}.cop-advanced{margin-top:16px}
    .chart-detail{position:fixed;z-index:1000;max-width:min(320px,85vw);padding:8px;background:var(--card-background-color,#fff);color:var(--primary-text-color,#17233b);border:1px solid var(--divider-color,#66758d);border-radius:6px;box-shadow:0 2px 8px #0004;pointer-events:none;font-size:12px}.chart-detail[hidden]{display:none}svg rect:focus,svg circle:focus,svg rect:hover,svg circle:hover{filter:brightness(1.15);outline:none;stroke:var(--primary-color,#0785db);stroke-width:2}
    :host{display:block;background:var(--primary-background-color,#f4f7fb);color:var(--primary-text-color,#17233b);min-height:100%;font-family:var(--paper-font-body1_-_font-family,Inter,system-ui,sans-serif)}
    *{box-sizing:border-box} main{max-width:1600px;margin:auto;padding:24px 26px 40px} header{display:flex;align-items:center;justify-content:space-between;gap:20px;margin-bottom:14px}.brand{display:flex;align-items:center;gap:18px}.brand>ha-icon{--mdc-icon-size:62px;color:#0984d8}.brand h1{font-size:34px;line-height:1;margin:0;color:var(--primary-text-color,#111827)}.brand p{margin:6px 0 0;font-size:18px;color:var(--secondary-text-color,#65728a)}.connection{display:flex;align-items:center;gap:10px}.connection i{width:12px;height:12px;border-radius:50%;background:#20a35a}.connection div{display:flex;flex-direction:column}.connection span{font-size:12px;color:var(--secondary-text-color,#65728a);margin-top:4px}
    .tabs{display:flex;gap:20px;border-bottom:1px solid var(--divider-color,#dce4ee);overflow-x:auto}.tab{display:flex;align-items:center;gap:10px;border:0;border-bottom:3px solid transparent;background:none;color:var(--secondary-text-color,#41506a);padding:18px 14px;font-size:15px;white-space:nowrap;cursor:pointer}.tab.active{color:var(--primary-color,#0785db);border-bottom-color:var(--primary-color,#0785db);font-weight:700}.content{padding-top:22px}.toolbar,.period,.pager{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-bottom:14px}.toolbar>div{display:flex;flex-direction:column}.toolbar span{font-size:12px;color:var(--secondary-text-color,#65728a)}.period{justify-content:flex-start;flex-wrap:wrap;padding:12px;background:var(--secondary-background-color,#f2f6fa);border-radius:8px}.period label{display:flex;gap:6px;align-items:center}.card{background:var(--card-background-color,#fff);border:1px solid var(--divider-color,#e0e7ef);border-radius:12px;box-shadow:0 3px 12px rgba(35,65,100,.05);padding:18px;min-width:0}.card h2{display:flex;align-items:center;gap:10px;font-size:17px;margin:0 0 16px}.card h2 ha-icon{color:#233b5b}.kpis{display:grid;grid-template-columns:repeat(6,minmax(0,1fr));gap:12px;margin-bottom:18px}.kpi{display:flex;gap:13px;align-items:flex-start}.kpi-icon{display:grid;place-items:center;width:48px;height:48px;border-radius:50%;flex:none}.kpi-icon.blue{color:#0785db;background:#e7f4fe}.kpi-icon.red{color:#ef4444;background:#fff0f0}.kpi-icon.orange{color:#f59e0b;background:#fff6e5}.kpi-icon.amber{color:#f6a800;background:#fff8df}.kpi-icon.green{color:#159b5b;background:#eaf9f1}.kpi-icon ha-icon{--mdc-icon-size:27px}.kpi>div:last-child{display:flex;flex-direction:column;min-width:0}.kpi span{font-size:14px;line-height:1.3}.kpi strong{font-size:24px;margin-top:3px;white-space:nowrap}.kpi small{color:var(--secondary-text-color,#65728a);margin-top:7px}.grid{display:grid;gap:14px;margin-bottom:14px}.top-grid{grid-template-columns:1.3fr 1fr .85fr}.bottom-grid{grid-template-columns:1fr .95fr 1.35fr}.wide{min-width:0}.chart{width:100%;height:220px}.chart line{stroke:var(--divider-color,#dbe4ee);stroke-width:1}.chart text{font-size:11px;fill:var(--secondary-text-color,#66758d)}.chart circle{fill:#46a4ef;stroke:#fff;stroke-width:2}.response-curve circle.electric,.dot.electric{fill:#ef4444;background:#ef4444}.response-curve rect.thermal,.dot.thermal{fill:#159b5b;background:#159b5b}.response-curve .cop-label{font-weight:700;fill:#17233b}.thermal-form{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;margin:16px 0}.thermal-form label{display:flex;flex-direction:column;gap:5px;font-size:12px}.thermal-form input,.thermal-form select{min-height:38px}.temp-chart-shell{width:100%;max-width:100%;margin-top:10px;overflow:hidden}.temp-chart{display:block;width:100%;height:auto;aspect-ratio:320/190;max-height:230px;overflow:hidden}.temp-chart text{font-size:10px;fill:var(--secondary-text-color,#66758d)}.temp-grid,.temp-axis{stroke:var(--divider-color,#dbe4ee);stroke-width:1}.temp-line{fill:none;stroke-width:2}.temp-line.t0,.temp-point.t0,.temp-range.t0{stroke:#ef4444}.temp-line.t1,.temp-point.t1,.temp-range.t1{stroke:#238ee8}.temp-line.t2,.temp-point.t2,.temp-range.t2{stroke:#f59e0b}.temp-line.t3,.temp-point.t3,.temp-range.t3{stroke:#159b5b}.temp-point{fill:var(--card-background-color,#fff);stroke-width:2}.temp-range{stroke-width:1;opacity:.65}.temp-hit{fill:transparent;stroke:transparent;pointer-events:all}.temp-chart g:focus .temp-hit{stroke:var(--primary-color,#0785db);stroke-width:1;outline:none}.temp-chart-caption{margin:8px 0 0;overflow-wrap:anywhere}.bars{height:185px;border-bottom:1px solid var(--divider-color,#dbe4ee);display:flex;align-items:flex-end;justify-content:space-around;gap:10px;padding:10px 10px 0}.bar-col{height:100%;display:flex;flex-direction:column;justify-content:flex-end;align-items:center;gap:6px;font-size:11px;color:var(--secondary-text-color,#65728a)}.bar{width:26px;display:flex;flex-direction:column;justify-content:flex-end;border-radius:3px 3px 0 0;overflow:hidden;background:#eef2f6}.seg{display:block;width:100%}.heat{background:#ef4444}.dhw{background:#f59e0b}.cool{background:#238ee8}.idle{background:#8b9bb0}.other{background:#91c788}.unknown{background:#8b5cf6}.legend{display:flex;justify-content:center;align-items:center;gap:7px;font-size:12px;margin-top:12px;flex-wrap:wrap}.dot{width:10px;height:10px;border-radius:2px;margin-left:8px}.upcoming{min-height:150px;border-radius:10px;background:linear-gradient(145deg,#f1f8ff,#e9f4fc);display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center;gap:8px;color:#2269a5;padding:18px}.upcoming span{font-size:13px;color:#496980}.temperature{font-size:34px;font-weight:700;margin:12px 0}.muted{color:var(--secondary-text-color,#65728a);font-size:13px}.mini-stats{display:flex;gap:20px;border-top:1px solid var(--divider-color,#e0e7ef);padding-top:14px}.mini-stats span{display:flex;flex-direction:column;color:var(--secondary-text-color,#65728a);font-size:12px}.mini-stats b{color:var(--primary-text-color,#17233b);margin-top:4px}.table-wrap{overflow:auto}table{width:100%;border-collapse:collapse;font-size:12px}th{background:var(--secondary-background-color,#f2f6fa);text-align:left}th,td{padding:9px 8px;border-bottom:1px solid var(--divider-color,#e4eaf0);white-space:nowrap}.quality{display:inline-flex;padding:3px 7px;border-radius:12px;background:#eef2f6;text-transform:capitalize}.quality.good{background:#e5f7ed;color:#08743d}.quality.partial,.quality.filtered{background:#fff4d6;color:#8a5900}.quality.missing,.quality.unreconciled{background:#ffe9e8;color:#a82e28}.empty{min-height:150px;display:grid;place-items:center;text-align:center;color:var(--secondary-text-color,#65728a);padding:20px}.status-card{min-width:0}.roadmap{max-width:720px;margin:50px auto;text-align:center;padding:54px}.roadmap>ha-icon{--mdc-icon-size:64px;color:var(--primary-color,#0785db)}.roadmap h2{display:block;font-size:28px;margin-top:18px}.roadmap b{color:var(--primary-color,#0785db)}.roadmap p{color:var(--secondary-text-color,#65728a)}.page-card{padding:24px}.section-head{display:flex;justify-content:space-between;align-items:center}.section-head p{margin:4px 0 18px;color:var(--secondary-text-color,#65728a)}button.refresh,button.csv,button.apply-period,button.previous,button.next,.primary{border:0;border-radius:8px;background:var(--primary-color,#0785db);color:#fff;padding:10px 15px;text-decoration:none;cursor:pointer}.settings-grid{display:grid;grid-template-columns:1fr 1.6fr;gap:16px}.notice{grid-column:1/-1}dl{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-bottom:24px}dt{color:var(--secondary-text-color,#65728a)}dd{margin:0;text-align:right;font-weight:600}.mapping{display:grid;gap:1px;background:var(--divider-color,#e0e7ef);border:1px solid var(--divider-color,#e0e7ef);border-radius:8px;overflow:hidden}.mapping>div{display:grid;grid-template-columns:1fr 1.25fr;gap:12px;background:var(--card-background-color,#fff);padding:10px}.mapping code{color:var(--secondary-text-color,#65728a);overflow-wrap:anywhere}.loading{display:grid;place-items:center;gap:12px;padding:100px}.error{padding:18px;border-radius:10px;background:#ffe9e8;color:#a82e28}
    .other-hvac{background:#14b8a6}.missing{color:#a82e28;background:#ffe9e8}.not-configured{font-size:24px;font-weight:700;color:var(--secondary-text-color,#65728a);margin:22px 0}.warning,.discrepancy{color:#b45309}.split-quality{display:flex;flex-direction:column;gap:3px;align-items:center}.quality.temperature-missing{background:#eef2f6;color:#56657a}.quality.unknown{background:#eef2f6;color:#56657a}.quality-layers{display:flex;align-items:center;gap:9px;flex-wrap:wrap;margin:0 0 14px}.quality-layers>span{white-space:nowrap}.equipment-charts{display:grid;grid-template-columns:1fr 1fr;gap:20px;margin-top:20px}.device-bars>div{display:grid;grid-template-columns:minmax(120px,1fr) 2fr 65px;gap:10px;align-items:center;margin:8px 0}.device-bars i{height:12px;background:#eef2f6;border-radius:6px;overflow:hidden}.device-bars i b{display:block;height:100%}.pv-chart{width:100%;height:220px}.pv-chart .pv{fill:#f6a800}.pv-chart .grid-import{fill:#238ee8}.pv-chart .grid-export{fill:#8b5cf6}.pv-chart .self-use{fill:#159b5b}.pv-chart .household{fill:#8b9bb0}.backfill-controls{display:flex;align-items:center;gap:14px;flex-wrap:wrap;padding:12px;background:var(--secondary-background-color,#f2f6fa);border-radius:8px}.backfill-controls label{display:flex;align-items:center;gap:7px}.backfill-result{border-left:4px solid var(--primary-color,#0785db);padding:4px 14px;margin:12px 0}.backfill-result p{margin:8px 0;overflow-wrap:anywhere}
    .monthly-controls{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-bottom:12px}.monthly-controls label{display:flex;gap:7px;align-items:center}.metric-selector{display:flex;gap:8px 18px;flex-wrap:wrap;border:1px solid var(--divider-color,#dbe4ee);border-radius:8px;margin:0 0 16px;padding:10px 14px}.metric-selector label{display:flex;gap:5px;align-items:center;font-size:12px}.metric-selector small{color:var(--secondary-text-color,#65728a)}.monthly-chart-wrap{overflow-x:auto}.monthly-chart{width:100%;min-width:900px;height:350px}.monthly-chart line,.monthly-percent line{stroke:var(--divider-color,#dbe4ee);stroke-width:1}.monthly-chart .zero-line{stroke:#52647d;stroke-width:1.5}.monthly-chart text,.monthly-percent text{font-size:11px;fill:var(--secondary-text-color,#65728a)}.monthly-chart .month-label{text-anchor:start}.monthly-line{fill:none;stroke-width:2.5}.monthly-point{stroke:#fff;stroke-width:1.5}.monthly-legend{display:flex;gap:8px 16px;flex-wrap:wrap;justify-content:center;font-size:12px}.monthly-legend span{display:flex;align-items:center;gap:5px}.monthly-legend i{display:inline-block;width:10px;height:10px;border-radius:2px}.monthly-percent svg{width:100%;min-width:900px;height:125px}.monthly-percent h3{font-size:14px}.monthly-table th small{display:block;color:var(--secondary-text-color,#65728a);font-weight:400}.monthly-table td:first-child{font-weight:700}
    @media(max-width:1200px){.kpis{grid-template-columns:repeat(3,1fr)}.top-grid,.bottom-grid{grid-template-columns:1fr 1fr}.status-card,.bottom-grid .wide{grid-column:1/-1}}
    .period .conditional{display:none}.period .conditional.visible{display:flex}button:disabled{opacity:.45;cursor:not-allowed}
    @media(max-width:800px){main{padding:12px 9px}.brand>ha-icon{--mdc-icon-size:42px}.brand h1{font-size:23px}.brand p{font-size:13px}.connection{display:none}.tabs{gap:2px}.tab{padding:13px 11px;min-height:44px}.tab span{display:none}.kpis{grid-template-columns:1fr}.top-grid,.bottom-grid,.settings-grid,.equipment-charts,.thermal-form{grid-template-columns:1fr}.status-card,.bottom-grid .wide,.notice{grid-column:auto}.section-head{align-items:flex-start}.mapping>div{grid-template-columns:1fr}.mini-stats{flex-wrap:wrap}.device-bars>div{grid-template-columns:1fr}.period,.monthly-controls{align-items:stretch;flex-direction:column}.period label,.monthly-controls label{justify-content:space-between}.period input,.period select,.period button,.toolbar button,.pager button,.primary,.monthly-controls input{min-height:44px}.metric-selector{display:grid;grid-template-columns:1fr}.metric-selector label{min-height:36px}.card{padding:14px}.chart,.pv-chart{height:180px}.bars{height:120px}.empty,.upcoming{min-height:72px}.table-wrap,.monthly-chart-wrap{max-width:100%;overflow-x:auto;-webkit-overflow-scrolling:touch}.table-wrap th:first-child,.table-wrap td:first-child{position:sticky;left:0;background:var(--card-background-color,#fff);z-index:1}.table-wrap th:first-child{background:var(--secondary-background-color,#f2f6fa)}.pager{flex-wrap:wrap}.pager span{order:-1;width:100%;text-align:center}}
    .bar-chart-shell{position:relative;padding-left:48px}.bar-axis{position:absolute;left:0;top:10px;bottom:0;width:48px}.bar-axis span{position:absolute;right:5px;transform:translateY(50%);font-size:10px;color:var(--secondary-text-color,#66758d);white-space:nowrap}
    .analysis-scroll{max-width:100%;overflow-x:auto}.analysis-plot{display:block;height:270px}.analysis-plot text{font-size:11px;fill:var(--secondary-text-color,#65728a)}.analysis-grid{stroke:var(--divider-color,#dce4ee);stroke-width:1}@media(max-width:800px){.analysis-plot{height:250px}}
    .kpis{grid-template-columns:repeat(auto-fit,minmax(min(100%,190px),1fr))}.kpi strong{font-size:clamp(16px,1.4vw,24px);white-space:normal;overflow-wrap:anywhere}.bottom-grid .wide{grid-column:1/-1}.overview-series{grid-template-columns:repeat(auto-fit,minmax(min(100%,360px),1fr))}.series-scroll{max-width:100%;overflow-x:auto}.series-scroll svg{display:block;max-width:none;font-size:10px;fill:var(--secondary-text-color,#66758d)}.pv-metrics{display:grid;grid-template-columns:repeat(auto-fit,minmax(120px,1fr));gap:12px}.pv-metrics b{overflow-wrap:anywhere}.bar-chart-shell{overflow-x:auto}.bar-axis{top:0;bottom:auto;height:150px}.bars{height:auto;min-width:260px;align-items:flex-start;padding:0;gap:6px;border:0}.bar-col{height:auto;justify-content:flex-start;min-width:36px;max-width:120px}.bar-plot{height:150px;display:flex;align-items:flex-end;border-bottom:1px solid var(--divider-color,#dbe4ee)}.split-details{font-size:10px;max-width:110px;overflow-wrap:anywhere}.split-details summary{cursor:pointer}.split-quality{align-items:flex-start}.split-details .quality{white-space:normal}.bottom-grid .wide .table-wrap{max-width:100%}
    .pv-chart line{stroke:var(--divider-color,#dbe4ee);stroke-width:.7}.pv-chart text{font-size:7px;fill:var(--secondary-text-color,#66758d)}
  `;
}

customElements.define("home-energy-intelligence-panel", HomeEnergyIntelligencePanel);

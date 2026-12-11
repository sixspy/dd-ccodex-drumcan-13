const { createApp, ref, computed, onMounted } = Vue;

const HALF_BENCH = "DC-HALF-13";

async function drumFetch(path, options, token) {
  const headers = Object.assign({ "Content-Type": "application/json" }, (options && options.headers) || {});
  if (token) headers.Authorization = "Bearer " + token;
  const res = await fetch(path, Object.assign({}, options || {}, { headers }));
  const text = await res.text();
  let data = {};
  if (text) {
    try { data = JSON.parse(text); } catch (e) { data = { message: text }; }
  }
  return { status: res.status, data };
}

createApp({
  setup() {
    const token = ref(sessionStorage.getItem("drumcan_token") || "");
    const display = ref(sessionStorage.getItem("drumcan_name") || "");
    const username = ref("can01");
    const password = ref("can01");
    const err = ref("");
    const busy = ref(false);
    const channels = ref([]);
    const folio = ref([]);
    const scrap = ref([]);
    const board = ref({ channels: [] });
    const preview = ref(null);
    const recoverMsg = ref({});
    const form = ref({
      channel: "CAN_A",
      arbitration_hex: "1A0",
      extended: false,
      brs: 1,
      brs_data: 1,
      esi: 0,
      dlc: 8,
      payload_hex: "0a1b2c3d4e5f6071",
      remote: false,
      sequence: 13,
      ecu_name: "INV-A",
      fd: true,
      bench_case: "",
    });

    const util = computed(() => {
      const rows = (board.value && board.value.channels) || [];
      if (!rows.length) return 0;
      return Math.max(...rows.map((r) => Number(r.load_pct || 0)));
    });
    const bytes = computed(() => {
      const hx = String(form.value.payload_hex || "").replace(/\s+/g, "");
      const out = [];
      for (let i = 0; i + 1 < hx.length; i += 2) out.push(hx.slice(i, i + 2).toUpperCase());
      return out;
    });
    const armedCount = computed(() => (preview.value && preview.value.report && preview.value.report.armed_cuts) || 0);

    async function refresh() {
      if (!token.value) return;
      const me = await drumFetch("/api/session/me", {}, token.value);
      if (me.status !== 200) {
        logout(false);
        return;
      }
      display.value = me.data.display_name || display.value;
      const ch = await drumFetch("/api/registry/channels", {}, token.value);
      channels.value = (ch.data && ch.data.channels) || [];
      if (channels.value.length && !channels.value.some((c) => c.name === form.value.channel)) {
        form.value.channel = channels.value[0].name;
      }
      const book = await drumFetch("/api/logbook", {}, token.value);
      folio.value = (book.data && book.data.rows) || [];
      const sc = await drumFetch("/api/scrap", {}, token.value);
      scrap.value = (sc.data && sc.data.rows) || [];
      const ld = await drumFetch("/api/loadboard?window_ms=1000", {}, token.value);
      board.value = ld.data || { channels: [] };
    }

    async function doLogin() {
      err.value = "";
      busy.value = true;
      try {
        const result = await drumFetch("/api/session/login", {
          method: "POST",
          body: JSON.stringify({ username: username.value, password: password.value }),
        });
        if (result.status !== 200 || !result.data.token) throw new Error(result.data.message || "登录失败");
        token.value = result.data.token;
        display.value = result.data.display_name || username.value;
        sessionStorage.setItem("drumcan_token", token.value);
        sessionStorage.setItem("drumcan_name", display.value);
        await refresh();
      } catch (e) {
        err.value = e.message || String(e);
      } finally {
        busy.value = false;
      }
    }

    async function logout(callApi) {
      if (callApi !== false && token.value) {
        await drumFetch("/api/session/logout", { method: "POST" }, token.value);
      }
      token.value = "";
      display.value = "";
      sessionStorage.removeItem("drumcan_token");
      sessionStorage.removeItem("drumcan_name");
    }

    function body() {
      const payload = {
        channel: form.value.channel,
        arbitration_hex: form.value.arbitration_hex,
        extended: !!form.value.extended,
        brs: Number(form.value.brs),
        brs_data: Number(form.value.brs_data),
        esi: Number(form.value.esi),
        dlc: Number(form.value.dlc),
        payload_hex: form.value.payload_hex,
        remote: !!form.value.remote,
        sequence: Number(form.value.sequence),
        ecu_name: form.value.ecu_name,
        fd: true,
      };
      if (form.value.bench_case) payload.bench_case = form.value.bench_case;
      return payload;
    }

    async function doPreview() {
      err.value = "";
      busy.value = true;
      try {
        const result = await drumFetch("/api/preview", { method: "POST", body: JSON.stringify(body()) }, token.value);
        if (result.status !== 200) throw new Error(result.data.message || "预览失败");
        preview.value = result.data;
      } catch (e) {
        err.value = e.message || String(e);
      } finally {
        busy.value = false;
      }
    }

    async function doFeed() {
      err.value = "";
      busy.value = true;
      try {
        const result = await drumFetch("/api/feed", { method: "POST", body: JSON.stringify(body()) }, token.value);
        if (result.status !== 200) throw new Error(result.data.message || "投喂失败");
        preview.value = result.data;
        const data = result.data;
        if (data.disposition === "scrap" && data.half_write) {
          err.value = "半写残页已退入废帧匣（页号 " + data.scrap_id + "），正式完整页零增";
        } else if (data.disposition === "folio") {
          err.value = "";
        }
        form.value.sequence = Number(form.value.sequence || 0) + 1;
        await refresh();
      } catch (e) {
        err.value = e.message || String(e);
      } finally {
        busy.value = false;
      }
    }

    function loadHalfBench() {
      form.value.bench_case = HALF_BENCH;
      form.value.payload_hex = "0a1b2c3d4e5f6071";
    }

    function clearBench() {
      form.value.bench_case = "";
    }

    async function confirmRecover(row, full) {
      recoverMsg.value = { id: row.id, text: "确认中…" };
      const payload = full ? { payload_hex: "0a1b2c3d4e5f6071" } : { payload_hex: null };
      const result = await drumFetch(
        "/api/scrap/" + row.id + "/recover",
        { method: "POST", body: JSON.stringify(payload) },
        token.value,
      );
      if (result.status === 200) {
        recoverMsg.value = { id: row.id, ok: true, text: "齐套完整帧已入册，新页号 " + result.data.folio_id };
      } else {
        recoverMsg.value = { id: row.id, ok: false, text: result.data.message || "确认被拒绝" };
      }
      await refresh();
    }

    onMounted(refresh);

    return {
      token, display, username, password, err, busy, channels, folio, scrap, board,
      preview, form, util, bytes, armedCount, recoverMsg, HALF_BENCH,
      doLogin, logout, doPreview, doFeed, loadHalfBench, clearBench, confirmRecover,
    };
  },
  template: `
  <div v-if="!token" class="auth">
    <div class="auth-box">
      <h1>DRUMCAN</h1>
      <p>车队 CAN FD 录包工作台 · 半写禁出完整正式页（drumcan-13）</p>
      <input v-model="username" placeholder="工号"/>
      <input v-model="password" type="password" placeholder="口令"/>
      <button class="act" :disabled="busy" @click="doLogin">进入录包台</button>
      <p class="err">{{ err }}</p>
    </div>
  </div>
  <div v-else class="bench">
    <div class="bar">
      <div class="brand">鼓罐录包台</div>
      <div>值班 {{ display }}</div>
      <div>总线峰值 {{ util.toFixed ? util.toFixed(2) : util }}%</div>
      <div class="load"><i :style="{ width: Math.min(100, Number(util) || 0) + '%' }"></i></div>
      <button class="ghost" @click="logout">退出</button>
    </div>
    <div class="work">
      <div class="card">
        <h2>CAN 帧投喂 · 字段格</h2>
        <div class="row" style="margin-bottom:8px">
          <button class="act" type="button" @click="loadHalfBench">载入台架 DC-HALF-13（半写）</button>
          <button class="ghost" type="button" @click="clearBench">清除台架标记</button>
          <span :class="form.bench_case === 'DC-HALF-13' ? 'err' : 'ok'">
            {{ form.bench_case === 'DC-HALF-13' ? '切口十三已武装：半写将退废帧匣' : '未武装：正常整笔入册' }}
          </span>
        </div>
        <div class="grid2">
          <div>
            <label>通道</label>
            <select v-model="form.channel">
              <option v-for="c in channels" :key="c.name" :value="c.name">{{ c.name }} · {{ c.note || '' }}</option>
            </select>
          </div>
          <div>
            <label>仲裁 ID 十六进制</label>
            <input v-model="form.arbitration_hex"/>
          </div>
          <div>
            <label>DLC</label>
            <input type="number" v-model.number="form.dlc"/>
          </div>
          <div>
            <label>序号</label>
            <input type="number" v-model.number="form.sequence"/>
          </div>
          <div>
            <label>BRS</label>
            <input type="number" v-model.number="form.brs"/>
          </div>
          <div>
            <label>ESI</label>
            <input type="number" v-model.number="form.esi"/>
          </div>
        </div>
        <label>载荷十六进制</label>
        <textarea rows="3" v-model="form.payload_hex"></textarea>
        <div class="row">
          <button class="act" :disabled="busy" @click="doPreview">只解码</button>
          <button class="act" :disabled="busy" @click="doFeed">写入录包</button>
          <span class="err">{{ err }}</span>
        </div>
      </div>
      <div class="card">
        <h2>载荷字节格 / 判定回显 · 切口武装 {{ armedCount }}</h2>
        <div class="bytes">
          <div v-for="(b,i) in bytes" :key="i" class="byte" :class="{flag: i===0}">{{ b }}</div>
        </div>
        <pre class="dump">{{ preview ? JSON.stringify(preview, null, 2) : '先点只解码或写入录包' }}</pre>
      </div>
    </div>
    <div class="tables">
      <div class="card">
        <h2>正式录包册 · 齐套展示栏（只列齐套完整页）</h2>
        <table>
          <tr><th>ID</th><th>仲裁</th><th>DLC</th><th>载荷字节</th><th>齐套</th></tr>
          <tr v-for="r in folio" :key="r.id">
            <td>{{ r.id }}</td>
            <td>{{ r.arbitration_hex }}</td>
            <td>{{ r.dlc }}</td>
            <td>{{ r.payload_len }}</td>
            <td :class="r.complete ? 'ok' : 'err'">{{ r.complete ? '齐套' : '残缺' }}</td>
          </tr>
        </table>
      </div>
      <div class="card">
        <h2>废帧匣 · 半写残页补齐确认</h2>
        <table>
          <tr><th>ID</th><th>摘要</th><th>载荷</th><th>确认</th></tr>
          <tr v-for="r in scrap" :key="r.id">
            <td>{{ r.id }}</td>
            <td>{{ r.summary }}</td>
            <td class="err">{{ r.payload_hex }}</td>
            <td>
              <div class="row">
                <button class="ghost" type="button" @click="confirmRecover(r, false)">空确认</button>
                <button class="act" type="button" @click="confirmRecover(r, true)">齐套补齐</button>
              </div>
              <p v-if="recoverMsg.id === r.id" :class="recoverMsg.ok ? 'ok' : 'err'" style="margin:4px 0 0">
                {{ recoverMsg.text }}
              </p>
            </td>
          </tr>
        </table>
      </div>
    </div>
    <div class="card" style="margin:0 12px 12px">
      <h2>总线负载板</h2>
      <div v-for="c in board.channels" :key="c.channel" class="row" style="margin-bottom:6px">
        <strong style="min-width:120px">{{ c.channel }} · {{ c.note }}</strong>
        <div class="load" style="max-width:360px">
          <i :style="{ width: Math.min(100, Number(c.load_pct) || 0) + '%', background: c.tone === 'alarm' ? 'var(--danger)' : (c.tone === 'watch' ? '#d8b46a' : 'var(--ok)') }"></i>
        </div>
        <span :class="c.tone === 'alarm' ? 'err' : 'ok'">{{ c.lamp }} {{ c.load_pct }}% / 门槛 {{ c.threshold_pct }}%</span>
      </div>
    </div>
  </div>
  `,
}).mount("#app");

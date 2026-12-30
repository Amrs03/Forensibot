import { DatePipe, DecimalPipe } from '@angular/common';
import { Component, OnDestroy, OnInit, computed, signal } from '@angular/core';

interface SystemInfo {
  time: number;
  hostname: string;
  temp_c: number | null;
  cpu_percent: number | null;
  load: number[] | null;
  mem_total_mb: number | null;
  mem_used_mb: number | null;
  disk_total_gb: number;
  disk_used_gb: number;
  uptime_s: number | null;
  db_found: boolean;
  services: Record<string, string>;
  addresses: string[];
  wifi: string | null;
  source?: 'local' | 'postgres';
  version?: { sha: string; short: string; subject: string; author: string; deployed_at: number; healthy: boolean } | null;
  server_time?: number;
}

interface RunFile {
  id: string;
  name: string;
  disposition: string | null;
  queue: string | null;
  score: number | null;
  attempts: number | null;
  problems: string[];
}

interface Run {
  run_id: string;
  case_id: string;
  status: string;
  created_at: number;
  updated_at: number;
  goal: string | null;
  model: string | null;
  model_calls: number | null;
  usage: { input_tokens?: number; output_tokens?: number; cache_read?: number; cache_write?: number } | null;
  plan: string[];
  summary: string | null;
  report_version: number | null;
  revisions: number | null;
  awaiting_approval: boolean;
  error: string | null;
  files: RunFile[];
}

interface AuditRow {
  id: number;
  run_id: string;
  ts: number;
  actor: string;
  event: string;
  file_id: string | null;
  reason: string | null;
  message: string | null;
}

interface Alert {
  id: number;
  ts: number;
  level: 'info' | 'success' | 'warning' | 'error';
  kind: string;
  title: string;
  message: string;
}

const MAX_AUDIT = 1000;
const TOAST_MS = 15000;

@Component({
  selector: 'app-root',
  imports: [DatePipe, DecimalPipe],
  templateUrl: './app.html',
  styleUrl: './app.css',
})
export class App implements OnInit, OnDestroy {
  protected readonly conn = signal<'connecting' | 'live' | 'lost'>('connecting');
  protected readonly system = signal<SystemInfo | null>(null);
  protected readonly runs = signal<Run[]>([]);
  protected readonly audit = signal<AuditRow[]>([]);
  protected readonly selectedId = signal<string | null>(null);
  protected readonly onlySelected = signal(false);
  protected readonly lastEventAt = signal<number | null>(null);
  protected readonly now = signal(Date.now());
  protected readonly loaded = signal(false);
  protected readonly alerts = signal<Alert[]>([]);
  protected readonly toasts = signal<Alert[]>([]);
  protected readonly showAllAlerts = signal(false);
  protected readonly notifyState = signal<NotificationPermission | 'unsupported'>(
    typeof Notification !== 'undefined' && window.isSecureContext ? Notification.permission : 'unsupported',
  );

  /** Newest first; three unless expanded. */
  protected readonly alertList = computed(() => {
    const all = [...this.alerts()].reverse();
    return this.showAllAlerts() ? all : all.slice(0, 3);
  });
  private readonly systemAt = signal<number | null>(null);

  /** Seconds since the Pi itself last reported (not since we last heard from the server). */
  protected readonly piAge = computed(() => {
    const s = this.system();
    const at = this.systemAt();
    if (!s || at === null) return null;
    const lagAtServer = s.server_time != null ? s.server_time - s.time : 0;
    return Math.max(0, Math.round(lagAtServer + (this.now() - at) / 1000));
  });

  protected readonly piOffline = computed(() => (this.piAge() ?? 0) > 30);

  protected readonly selected = computed(() => {
    const id = this.selectedId();
    const runs = this.runs();
    return runs.find((r) => r.run_id === id) ?? runs[0] ?? null;
  });

  /** Newest first, optionally limited to the selected run. */
  protected readonly feed = computed(() => {
    const sel = this.selected();
    const rows = this.onlySelected() && sel ? this.audit().filter((a) => a.run_id === sel.run_id) : this.audit();
    return rows.slice(-200).reverse();
  });

  protected readonly active = computed(
    () => this.runs().filter((r) => r.status === 'running' || r.status === 'awaiting_approval').length,
  );

  protected readonly staleSeconds = computed(() => {
    const t = this.lastEventAt();
    return t === null ? null : Math.max(0, Math.round((this.now() - t) / 1000));
  });

  private source?: EventSource;
  private clock?: ReturnType<typeof setInterval>;

  ngOnInit(): void {
    this.connect();
    this.clock = setInterval(() => this.now.set(Date.now()), 1000);
  }

  ngOnDestroy(): void {
    this.source?.close();
    clearInterval(this.clock);
  }

  private connect(): void {
    const es = new EventSource('api/stream');
    this.source = es;
    es.onopen = () => this.conn.set('live');
    // EventSource reconnects by itself; we only reflect the state.
    es.onerror = () => this.conn.set(es.readyState === EventSource.CLOSED ? 'lost' : 'connecting');
    es.addEventListener('system', (e) => {
      this.system.set(JSON.parse((e as MessageEvent).data));
      this.systemAt.set(Date.now());
      this.touch();
    });
    es.addEventListener('runs', (e) => {
      this.runs.set(JSON.parse((e as MessageEvent).data));
      this.loaded.set(true);
      this.touch();
    });
    es.addEventListener('alerts', (e) => {
      this.onAlerts(JSON.parse((e as MessageEvent).data));
      this.touch();
    });
    es.addEventListener('audit', (e) => {
      const msg: { reset: boolean; rows: AuditRow[] } = JSON.parse((e as MessageEvent).data);
      this.audit.update((cur) => (msg.reset ? msg.rows : [...cur, ...msg.rows]).slice(-MAX_AUDIT));
      this.touch();
    });
  }

  private onAlerts(msg: { reset: boolean; rows: Alert[] }): void {
    if (msg.reset) {
      this.alerts.set(msg.rows);
      return;
    }
    this.alerts.update((cur) => [...cur, ...msg.rows].slice(-100));
    for (const a of msg.rows) {
      this.toasts.update((t) => [...t, a]);
      setTimeout(() => this.dismiss(a), TOAST_MS);
      if (this.notifyState() === 'granted') {
        try {
          new Notification(`ForensiBot: ${a.title}`, { body: a.message, tag: `forensibot-${a.id}` });
        } catch {
          // some browsers only allow notifications from a service worker; the toast still shows
        }
      }
    }
  }

  protected dismiss(a: Alert): void {
    this.toasts.update((t) => t.filter((x) => x.id !== a.id));
  }

  protected toggleAlerts(): void {
    this.showAllAlerts.update((v) => !v);
  }

  protected async enableNotifications(): Promise<void> {
    this.notifyState.set(await Notification.requestPermission());
  }

  private touch(): void {
    this.conn.set('live');
    this.lastEventAt.set(Date.now());
  }

  protected select(run: Run): void {
    this.selectedId.set(run.run_id);
  }

  protected toggleOnlySelected(): void {
    this.onlySelected.update((v) => !v);
  }

  protected pct(used: number | null | undefined, total: number | null | undefined): number {
    return used != null && total ? Math.min(100, Math.round((100 * used) / total)) : 0;
  }

  protected uptime(s: number | null | undefined): string {
    if (s == null) return 'unknown';
    const d = Math.floor(s / 86400);
    const h = Math.floor((s % 86400) / 3600);
    const m = Math.floor((s % 3600) / 60);
    return d ? `${d}d ${h}h` : h ? `${h}h ${m}m` : `${m}m`;
  }

  protected ago(s: number | null): string {
    if (s == null) return '';
    if (s < 90) return `${s} seconds ago`;
    if (s < 5400) return `${Math.round(s / 60)} minutes ago`;
    if (s < 172800) return `${Math.round(s / 3600)} hours ago`;
    return `${Math.round(s / 86400)} days ago`;
  }

  protected statusLabel(status: string): string {
    return status.replaceAll('_', ' ');
  }

  protected queueLabel(q: string | null): string {
    return q ? q.replaceAll('_', ' ') : '';
  }

  protected tempLevel(t: number | null | undefined): string {
    return t == null ? '' : t >= 80 ? 'bad' : t >= 70 ? 'warn' : 'ok';
  }

  /** LAN IPv4 addresses, without the USB-gadget link the Pi always has. */
  protected ipv4(s: SystemInfo): string {
    return (s.addresses ?? []).filter((a) => !a.includes(':') && !a.startsWith('10.12.')).join(', ');
  }

  protected serviceNames(s: SystemInfo): string[] {
    return Object.keys(s.services ?? {});
  }

  protected isDenied(a: AuditRow): boolean {
    return !!a.reason || a.event.includes('DENIED') || a.event.includes('BLOCKED');
  }
}

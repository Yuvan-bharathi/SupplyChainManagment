import React, { useEffect, useState } from 'react';
import {
  CheckCircle2,
  Clock,
  Filter,
  FolderSearch,
  Mail,
  Play,
  RefreshCw,
  Save,
  ShieldAlert,
} from 'lucide-react';
import { Card } from '@/components/primitives/Card';
import { Badge } from '@/components/primitives/Badge';
import { Button } from '@/components/primitives/Button';
import { GearLoader } from '@/components/feedback/GearLoader';
import { apiClient } from '@/services/api/client';

export const MailWatcherAdminView: React.FC = () => {
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [polling, setPolling] = useState(false);
  const [banner, setBanner] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [enabled, setEnabled] = useState(true);
  const [imapHost, setImapHost] = useState('imap.gmail.com');
  const [imapPort, setImapPort] = useState(993);
  const [imapUser, setImapUser] = useState('');
  const [imapPassword, setImapPassword] = useState('');
  const [hasPassword, setHasPassword] = useState(false);
  const [keywordsText, setKeywordsText] = useState('po, purchase order');
  const [extensionsText, setExtensionsText] = useState('.pdf');
  const [matchMode, setMatchMode] = useState<'keyword_or_attachment' | 'keyword_and_attachment' | 'keyword_only'>(
    'keyword_or_attachment',
  );
  const [pollIntervalSeconds, setPollIntervalSeconds] = useState(30);
  const [lookbackDays, setLookbackDays] = useState(30);
  const [sinceDate, setSinceDate] = useState('');
  const [includeSpam, setIncludeSpam] = useState(true);
  const [maxEmailsPerFolder, setMaxEmailsPerFolder] = useState(15);
  const [statusInfo, setStatusInfo] = useState<any>({});

  const loadConfig = async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await apiClient.get<{ config: any; status: any }>('/plant-head/mail-watcher-config');
      const c = res?.config || {};
      setEnabled(Boolean(c.enabled ?? true));
      setImapHost(c.imapHost || 'imap.gmail.com');
      setImapPort(Number(c.imapPort || 993));
      setImapUser(c.imapUser || '');
      setHasPassword(Boolean(c.hasPassword));
      setKeywordsText(Array.isArray(c.keywords) ? c.keywords.join(', ') : 'po, purchase order');
      setExtensionsText(Array.isArray(c.allowedExtensions) ? c.allowedExtensions.join(', ') : '.pdf');
      setMatchMode(c.matchMode || 'keyword_or_attachment');
      setPollIntervalSeconds(Number(c.pollIntervalSeconds || 30));
      setLookbackDays(Number(c.lookbackDays ?? 30));
      setSinceDate(c.sinceDate || '');
      setIncludeSpam(Boolean(c.includeSpam ?? true));
      setMaxEmailsPerFolder(Number(c.maxEmailsPerFolder || 15));
      setStatusInfo(res?.status || {});
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Unable to load Mail Watcher configuration.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void loadConfig();
  }, []);

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setBanner(null);
    setError(null);
    try {
      const payload = {
        enabled,
        imapHost: imapHost.trim() || 'imap.gmail.com',
        imapPort: Number(imapPort) || 993,
        imapUser: imapUser.trim(),
        imapPassword: imapPassword.trim(),
        keywords: keywordsText
          .split(',')
          .map((s) => s.trim())
          .filter(Boolean),
        allowedExtensions: extensionsText
          .split(',')
          .map((s) => s.trim())
          .filter(Boolean),
        matchMode,
        pollIntervalSeconds: Math.max(5, Number(pollIntervalSeconds) || 30),
        lookbackDays: Math.max(0, Number(lookbackDays) || 0),
        sinceDate: sinceDate.trim(),
        includeSpam,
        maxEmailsPerFolder: Math.max(5, Math.min(50, Number(maxEmailsPerFolder) || 15)),
      };
      const res = await apiClient.post<{ ok: boolean; config: any }>('/plant-head/mail-watcher-config', payload);
      setHasPassword(Boolean(res?.config?.hasPassword));
      setImapPassword('');
      setBanner('Mail Watcher configuration saved. The agent will apply these rules on its next poll.');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to save configuration.');
    } finally {
      setSaving(false);
    }
  };

  const handlePollNow = async () => {
    setPolling(true);
    setBanner(null);
    setError(null);
    try {
      const res = await apiClient.post<{ ok: boolean; ingested: number; status: any }>(
        '/plant-head/mail-watcher-config/poll-now',
        {},
      );
      setStatusInfo(res?.status || {});
      setBanner(
        `Scan completed across ${(res?.status?.foldersScanned || ['INBOX']).join(', ')} — ${res?.ingested ?? 0} new PO email(s) ingested.`,
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Manual mail poll failed.');
    } finally {
      setPolling(false);
    }
  };

  if (loading) return <GearLoader label="Loading Mail Watcher Admin configuration..." />;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <Mail className="w-5 h-5 text-purple-600" />
          <div>
            <h1 className="text-xl font-bold text-[var(--text-primary)]">Mail Watcher Admin</h1>
            <p className="text-xs text-[var(--text-muted)]">
              Configure the monitored mailbox, PO catching keywords, polling timeline, and Spam folder scanning
            </p>
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button size="sm" variant="secondary" onClick={() => void loadConfig()}>
            <RefreshCw className="w-3.5 h-3.5 mr-1" /> Refresh
          </Button>
          <Button size="sm" variant="primary" disabled={polling} onClick={() => void handlePollNow()}>
            <Play className="w-3.5 h-3.5 mr-1" />
            {polling ? 'Scanning INBOX & Spam...' : 'Poll INBOX & Spam Now'}
          </Button>
        </div>
      </div>

      {banner && (
        <Card className="p-3 border border-emerald-200 bg-emerald-50 text-xs text-emerald-900 flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 text-emerald-600 shrink-0" />
          <span>{banner}</span>
        </Card>
      )}
      {error && (
        <Card className="p-3 border border-rose-200 bg-rose-50 text-xs text-rose-900 flex items-center gap-2">
          <ShieldAlert className="w-4 h-4 text-rose-600 shrink-0" />
          <span>{error}</span>
        </Card>
      )}

      {/* Live Status Strip */}
      <Card className="p-4 rounded-2xl border border-[var(--border-subtle)] bg-white grid grid-cols-2 md:grid-cols-4 gap-3 text-xs">
        <div>
          <div className="text-[var(--text-muted)]">Watcher Status</div>
          <Badge variant={enabled ? 'green' : 'orange'}>{enabled ? 'ACTIVE' : 'PAUSED'}</Badge>
        </div>
        <div>
          <div className="text-[var(--text-muted)]">Watched Mailbox</div>
          <div className="font-mono font-semibold text-purple-700 truncate">{statusInfo.watchedEmail || imapUser || 'Not configured'}</div>
        </div>
        <div>
          <div className="text-[var(--text-muted)]">Folders Scanned</div>
          <div className="font-semibold">
            {Array.isArray(statusInfo.foldersScanned) && statusInfo.foldersScanned.length > 0
              ? statusInfo.foldersScanned.join(', ')
              : includeSpam
                ? 'INBOX, Spam / Junk'
                : 'INBOX'}
          </div>
        </div>
        <div>
          <div className="text-[var(--text-muted)]">Last Poll (UTC)</div>
          <div className="font-semibold">{statusInfo.lastPollAt || 'Waiting for next poll'}</div>
        </div>
      </Card>

      <form onSubmit={(e) => void handleSave(e)} className="space-y-4">
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          {/* Mailbox & IMAP */}
          <Card className="p-4 rounded-2xl border border-[var(--border-subtle)] bg-white space-y-3 text-xs">
            <h2 className="text-sm font-bold text-[var(--text-primary)] flex items-center gap-2">
              <Mail className="w-4 h-4 text-purple-600" /> Mailbox &amp; IMAP Connection
            </h2>
            <label className="flex items-center gap-2 cursor-pointer">
              <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} />
              <span className="font-semibold">Enable Mail Watcher Agent</span>
            </label>
            <div>
              <label className="block text-[var(--text-muted)] mb-1">Email Address to Listen</label>
              <input
                type="email"
                required
                className="w-full px-3 py-1.5 rounded-lg border border-[var(--border-subtle)]"
                placeholder="orders@company.com"
                value={imapUser}
                onChange={(e) => setImapUser(e.target.value)}
              />
            </div>
            <div>
              <label className="block text-[var(--text-muted)] mb-1">
                App Password {hasPassword && <span className="text-emerald-700">(configured — leave blank to keep existing)</span>}
              </label>
              <input
                type="password"
                className="w-full px-3 py-1.5 rounded-lg border border-[var(--border-subtle)]"
                placeholder="Enter new IMAP / Gmail App Password only if changing"
                value={imapPassword}
                onChange={(e) => setImapPassword(e.target.value)}
              />
            </div>
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="block text-[var(--text-muted)] mb-1">IMAP Host</label>
                <input
                  className="w-full px-3 py-1.5 rounded-lg border border-[var(--border-subtle)]"
                  value={imapHost}
                  onChange={(e) => setImapHost(e.target.value)}
                />
              </div>
              <div>
                <label className="block text-[var(--text-muted)] mb-1">IMAP Port</label>
                <input
                  type="number"
                  className="w-full px-3 py-1.5 rounded-lg border border-[var(--border-subtle)]"
                  value={imapPort}
                  onChange={(e) => setImapPort(Number(e.target.value))}
                />
              </div>
            </div>
          </Card>

          {/* Catching Keywords & Spam */}
          <Card className="p-4 rounded-2xl border border-[var(--border-subtle)] bg-white space-y-3 text-xs">
            <h2 className="text-sm font-bold text-[var(--text-primary)] flex items-center gap-2">
              <Filter className="w-4 h-4 text-purple-600" /> Catching Parameters &amp; Keywords
            </h2>
            <div>
              <label className="block text-[var(--text-muted)] mb-1">Keywords to Catch (comma-separated, subject/body/filename)</label>
              <input
                className="w-full px-3 py-1.5 rounded-lg border border-[var(--border-subtle)]"
                placeholder="po, purchase order, rfq, order confirmation"
                value={keywordsText}
                onChange={(e) => setKeywordsText(e.target.value)}
              />
            </div>
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="block text-[var(--text-muted)] mb-1">Attachment Extensions</label>
                <input
                  className="w-full px-3 py-1.5 rounded-lg border border-[var(--border-subtle)]"
                  placeholder=".pdf, .xlsx"
                  value={extensionsText}
                  onChange={(e) => setExtensionsText(e.target.value)}
                />
              </div>
              <div>
                <label className="block text-[var(--text-muted)] mb-1">Match Rule</label>
                <select
                  className="w-full px-3 py-1.5 rounded-lg border border-[var(--border-subtle)]"
                  value={matchMode}
                  onChange={(e) => setMatchMode(e.target.value as any)}
                >
                  <option value="keyword_or_attachment">Keyword OR Attachment</option>
                  <option value="keyword_and_attachment">Keyword AND Attachment</option>
                  <option value="keyword_only">Keyword Only</option>
                </select>
              </div>
            </div>
            <label className="flex items-center gap-2 pt-1 cursor-pointer p-2.5 rounded-xl border border-purple-200 bg-purple-50/50">
              <input type="checkbox" checked={includeSpam} onChange={(e) => setIncludeSpam(e.target.checked)} />
              <div>
                <div className="font-semibold text-purple-900 flex items-center gap-1.5">
                  <FolderSearch className="w-3.5 h-3.5 text-purple-600" />
                  Read Emails from Spam / Junk Folder as well
                </div>
                <div className="text-[11px] text-purple-800">
                  Scans INBOX and Spam/Junk ([Gmail]/Spam, Spam, Junk) so legitimate POs flagged as spam are never missed.
                </div>
              </div>
            </label>
          </Card>
        </div>

        {/* Timeline */}
        <Card className="p-4 rounded-2xl border border-[var(--border-subtle)] bg-white space-y-3 text-xs">
          <h2 className="text-sm font-bold text-[var(--text-primary)] flex items-center gap-2">
            <Clock className="w-4 h-4 text-purple-600" /> Polling Timeline &amp; Date Window
          </h2>
          <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
            <div>
              <label className="block text-[var(--text-muted)] mb-1">Poll Interval (seconds)</label>
              <input
                type="number"
                min={5}
                className="w-full px-3 py-1.5 rounded-lg border border-[var(--border-subtle)]"
                value={pollIntervalSeconds}
                onChange={(e) => setPollIntervalSeconds(Number(e.target.value))}
              />
            </div>
            <div>
              <label className="block text-[var(--text-muted)] mb-1">Lookback Timeline (Days, 0 = All)</label>
              <input
                type="number"
                min={0}
                className="w-full px-3 py-1.5 rounded-lg border border-[var(--border-subtle)]"
                value={lookbackDays}
                onChange={(e) => setLookbackDays(Number(e.target.value))}
              />
            </div>
            <div>
              <label className="block text-[var(--text-muted)] mb-1">Or Read Emails Since Date</label>
              <input
                type="date"
                className="w-full px-3 py-1.5 rounded-lg border border-[var(--border-subtle)]"
                value={sinceDate}
                onChange={(e) => setSinceDate(e.target.value)}
              />
            </div>
            <div>
              <label className="block text-[var(--text-muted)] mb-1">Max Emails / Folder / Poll</label>
              <input
                type="number"
                min={5}
                max={50}
                className="w-full px-3 py-1.5 rounded-lg border border-[var(--border-subtle)]"
                value={maxEmailsPerFolder}
                onChange={(e) => setMaxEmailsPerFolder(Number(e.target.value))}
              />
            </div>
          </div>

          <div className="pt-2 flex justify-end">
            <Button type="submit" size="sm" variant="primary" disabled={saving}>
              <Save className="w-3.5 h-3.5 mr-1.5" />
              {saving ? 'Saving...' : 'Save Mail Watcher Settings'}
            </Button>
          </div>
        </Card>
      </form>
    </div>
  );
};

import { openSystemSettings } from '@/compass/permissions';
import { t } from '@/i18n';

import { dialog } from './store';

export function photoPermissionDialog(status: 'denied' | 'denied-permanent'): void {
  dialog({
    title: t.report.attachmentPermissionTitle,
    body: status === 'denied' ? t.report.attachmentPermissionDenied : t.report.attachmentPermissionBlocked,
    actions:
      status === 'denied'
        ? [{ label: t.common.ok }]
        : [{ label: t.common.cancel }, { label: t.report.attachmentOpenSettings, kind: 'primary', onPress: () => void openSystemSettings() }],
  });
}

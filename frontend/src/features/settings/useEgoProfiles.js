import { ref } from 'vue'
import { request } from '../../lib/api'

export function createEgoProfilesState() {
  return {
    egoProfiles: ref([]),
    egoProfilesLoaded: ref(false),
    egoProfilesLoading: ref(false),
  }
}

export function egoPlatform(name) {
  const prefix = String(name || '').trim().split(/[_\-\s]/)[0].toUpperCase()
  if (prefix === 'JD') return { code: 'JD', kind: 'jd' }
  if (prefix === 'PDD') return { code: 'PDD', kind: 'pdd' }
  if (prefix === 'WPH' || prefix === 'VIP') return { code: 'WPH', kind: 'wph' }
  if (prefix === 'JST') return { code: 'JST', kind: 'jst' }
  if (prefix === 'TM' || prefix === 'TB') return { code: prefix, kind: 'tm' }
  if (prefix === 'DY') return { code: 'DY', kind: 'dy' }
  if (prefix === 'PUBLIC') return { code: 'PUB', kind: 'pub' }
  return { code: 'EGO', kind: 'other' }
}

export function useEgoProfiles({
  egoProfiles,
  egoProfilesLoaded,
  egoProfilesLoading,
  handleSessionExpired,
  me,
  showToast,
}) {
  let sequence = 0
  let controller = null

  function resetEgoProfiles() {
    sequence += 1
    controller?.abort()
    controller = null
    egoProfiles.value = []
    egoProfilesLoaded.value = false
    egoProfilesLoading.value = false
  }

  async function loadEgoProfiles({ quiet = false } = {}) {
    if (!me.value) return []
    const owner = me.value
    const current = ++sequence
    controller?.abort()
    const nextController = new AbortController()
    controller = nextController
    egoProfilesLoading.value = true
    try {
      const list = await request('/ego-profiles', { signal: nextController.signal })
      if (me.value !== owner || current !== sequence) return egoProfiles.value
      egoProfiles.value = Array.isArray(list) ? list : []
      egoProfilesLoaded.value = true
      return egoProfiles.value
    } catch (error) {
      if (error.name === 'AbortError' || me.value !== owner || current !== sequence) return egoProfiles.value
      if (error.status === 401) handleSessionExpired?.()
      else if (!quiet) showToast('error', 'Ego 账号载入失败', error.message)
      return egoProfiles.value
    } finally {
      if (controller === nextController) controller = null
      if (me.value === owner && current === sequence) egoProfilesLoading.value = false
    }
  }

  async function createEgoProfile(payload) {
    const created = await request('/ego-profiles', {
      method: 'POST',
      body: JSON.stringify(payload),
    })
    await loadEgoProfiles({ quiet: true })
    return created
  }

  async function updateEgoProfile(id, payload) {
    const updated = await request('/ego-profiles/' + id, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    })
    await loadEgoProfiles({ quiet: true })
    return updated
  }

  async function deleteEgoProfile(id) {
    await request('/ego-profiles/' + id, { method: 'DELETE' })
    await loadEgoProfiles({ quiet: true })
  }

  return {
    loadEgoProfiles,
    createEgoProfile,
    updateEgoProfile,
    deleteEgoProfile,
    resetEgoProfiles,
  }
}

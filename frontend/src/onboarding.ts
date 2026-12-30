import { ref } from 'vue'

export const ONBOARDING_STORAGE_KEY = 'backdropcraft.onboarding.v1'
export const onboardingOpen = ref(false)

export function hasSeenOnboarding(): boolean {
  try {
    return window.localStorage.getItem(ONBOARDING_STORAGE_KEY) === '1'
  } catch {
    return false
  }
}

export function markOnboardingSeen(): void {
  try {
    window.localStorage.setItem(ONBOARDING_STORAGE_KEY, '1')
  } catch {
    // Private browsing can block storage; the guide simply remains available manually.
  }
}

export function openOnboarding(): void {
  onboardingOpen.value = true
}

export function closeOnboarding(): void {
  markOnboardingSeen()
  onboardingOpen.value = false
}

export function resetOnboarding(): void {
  try {
    window.localStorage.removeItem(ONBOARDING_STORAGE_KEY)
  } catch {
    // Ignore storage failures.
  }
}

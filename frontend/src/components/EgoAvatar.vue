<script setup>
import { computed } from 'vue'
import { egoPlatform } from '../features/settings/useEgoProfiles'

const props = defineProps({
  name: { type: String, default: '' },
  size: { type: Number, default: 38 },
})

const kind = computed(() => egoPlatform(props.name).kind)
</script>

<template>
  <span
    class="ego-avatar"
    :class="kind"
    :style="{ width: size + 'px', height: size + 'px' }"
    aria-hidden="true"
  >
    <!-- JD: Origami Corgi (matches Ego avatar 28) -->
    <svg v-if="kind === 'jd'" viewBox="0 0 40 40" fill="none">
      <circle cx="20" cy="20" r="20" fill="#FDF09A" />
      <!-- Back ear -->
      <polygon points="15,10 19,14 14,15" fill="#C96418" />
      <!-- Body -->
      <polygon points="14,20 28,20 31,26 16,27" fill="#E68128" />
      <polygon points="28,20 32,23 31,26" fill="#F39F44" />
      <!-- White chest & belly -->
      <polygon points="12,18 16,20 17,27 12,24" fill="#FFFFFF" />
      <polygon points="17,25 27,25 26,28 16,28" fill="#FFFDF5" />
      <!-- Legs -->
      <polygon points="14,26 17,26 16,32 13,32" fill="#FFFFFF" />
      <polygon points="17,26 19,27 18,32 16,32" fill="#F2D7B6" />
      <polygon points="25,26 28,26 28,32 25,32" fill="#FFFFFF" />
      <polygon points="28,26 30,26 30,32 28,32" fill="#E68128" />
      <!-- Head -->
      <polygon points="8,16 14,13 18,17 14,21 9,19" fill="#F08D30" />
      <polygon points="8,16 12,17 11,20 9,19" fill="#FFFFFF" />
      <!-- Front ear -->
      <polygon points="12,9 16,14 11,14" fill="#E0731E" />
      <polygon points="12.6,10.6 14.8,13.6 12,13.6" fill="#F8BA78" />
      <!-- Tail -->
      <polygon points="30,20 33,18 32,22" fill="#FFFFFF" />
      <!-- Eye & nose -->
      <circle cx="11.5" cy="16.2" r="1.05" fill="#2A211B" />
      <circle cx="8.2" cy="17.1" r="1.1" fill="#2A211B" />
    </svg>

    <!-- PDD: Origami Elephant (matches Ego avatar 30) -->
    <svg v-else-if="kind === 'pdd'" viewBox="0 0 40 40" fill="none">
      <circle cx="20" cy="20" r="20" fill="#F798A8" />
      <!-- Trunk -->
      <polygon points="12,18 9,21 10,25 7,26 7,23 10,16" fill="#183A6B" />
      <!-- Head -->
      <polygon points="10,16 17,12 21,17 16,23 11,21" fill="#255494" />
      <!-- Body -->
      <polygon points="18,14 29,15 31,24 19,25" fill="#1D447B" />
      <polygon points="29,15 32,20 31,24" fill="#14325C" />
      <!-- Ear -->
      <polygon points="16,13 23,14 22,22 16,20" fill="#2F66AD" />
      <polygon points="16,13 22,22 16,20" fill="#234F8C" />
      <!-- Legs -->
      <polygon points="14,23 18,23 18,30 14,30" fill="#15335E" />
      <polygon points="20,24 24,24 24,30 20,30" fill="#1D447B" />
      <polygon points="26,23 30,23 30,30 26,30" fill="#15335E" />
      <!-- Tusk & eye -->
      <polygon points="11.5,21 13.5,21.5 11.5,23.5" fill="#FFFFFF" />
      <circle cx="13.8" cy="17" r="1.05" fill="#FFFFFF" />
      <circle cx="13.6" cy="17" r="0.55" fill="#0F223F" />
    </svg>

    <!-- TM / TB: Origami Cat (matches Ego avatar 27) -->
    <svg v-else-if="kind === 'tm'" viewBox="0 0 40 40" fill="none">
      <circle cx="20" cy="20" r="20" fill="#FBE0C2" />
      <polygon points="11,11 17,16 11,19" fill="#D96834" />
      <polygon points="29,11 23,16 29,19" fill="#C45625" />
      <polygon points="11,18 20,14 29,18 26,28 20,30 14,28" fill="#E67A45" />
      <polygon points="20,14 29,18 26,28 20,30" fill="#D46633" />
      <polygon points="15,23 20,21 25,23 20,29" fill="#FFF7EE" />
      <circle cx="15.5" cy="20.5" r="1.2" fill="#2A211B" />
      <circle cx="24.5" cy="20.5" r="1.2" fill="#2A211B" />
      <polygon points="18.8,23.5 21.2,23.5 20,25.2" fill="#3B2A22" />
    </svg>

    <!-- DY: Origami Fox (matches Ego avatar 31) -->
    <svg v-else-if="kind === 'dy'" viewBox="0 0 40 40" fill="none">
      <circle cx="20" cy="20" r="20" fill="#DCE9F8" />
      <polygon points="10,10 17,15 11,20" fill="#CC5320" />
      <polygon points="30,10 23,15 29,20" fill="#B54618" />
      <polygon points="11,18 20,14 29,18 20,31" fill="#E66B2F" />
      <polygon points="20,14 29,18 20,31" fill="#D45B22" />
      <polygon points="11,18 17,22 20,31" fill="#FFFFFF" />
      <polygon points="29,18 23,22 20,31" fill="#F2F4F7" />
      <circle cx="15.8" cy="20" r="1.15" fill="#232B33" />
      <circle cx="24.2" cy="20" r="1.15" fill="#232B33" />
      <polygon points="18.6,28.8 21.4,28.8 20,31" fill="#232B33" />
    </svg>

    <!-- WPH / VIP: Origami Bunny (Vipshop rose-violet palette) -->
    <svg v-else-if="kind === 'wph'" viewBox="0 0 40 40" fill="none">
      <circle cx="20" cy="20" r="20" fill="#F6E2F5" />
      <polygon points="13,7 18,16 12,17" fill="#C93A92" />
      <polygon points="27,7 22,16 28,17" fill="#A82778" />
      <polygon points="14,9.5 16.8,15.2 13.5,15.8" fill="#F9B8E1" />
      <polygon points="26,9.5 23.2,15.2 26.5,15.8" fill="#EE99CF" />
      <polygon points="11,20 20,15 29,20 26,30 20,32 14,30" fill="#DF4FA8" />
      <polygon points="20,15 29,20 26,30 20,32" fill="#C53B90" />
      <polygon points="15,24 20,22 25,24 20,30" fill="#FFF5FC" />
      <circle cx="15.8" cy="21.2" r="1.15" fill="#2A1C28" />
      <circle cx="24.2" cy="21.2" r="1.15" fill="#2A1C28" />
      <polygon points="18.9,24.4 21.1,24.4 20,25.9" fill="#8C1D64" />
    </svg>

    <!-- JST: Origami Whale (Jushuitan ocean-blue palette) -->
    <svg v-else-if="kind === 'jst'" viewBox="0 0 40 40" fill="none">
      <circle cx="20" cy="20" r="20" fill="#DCEFFD" />
      <polygon points="28,22 34,15 33,21 35,24 28,25" fill="#1859B8" />
      <polygon points="9,22 15,14 27,15 30,24 24,28 11,27" fill="#2876DE" />
      <polygon points="15,14 27,15 30,24 20,22" fill="#1E62C4" />
      <polygon points="9,22 19,23 24,28 11,27" fill="#F4F9FF" />
      <polygon points="16,25 22,25 19,31" fill="#1859B8" />
      <circle cx="13.8" cy="20.4" r="1.15" fill="#102542" />
    </svg>

    <!-- Default / PUBLIC: Origami Panda (matches Ego avatar 33) -->
    <svg v-else viewBox="0 0 40 40" fill="none">
      <circle cx="20" cy="20" r="20" fill="#DFF2E7" />
      <circle cx="12.5" cy="13.5" r="3.6" fill="#243128" />
      <circle cx="27.5" cy="13.5" r="3.6" fill="#243128" />
      <polygon points="11,17 20,13 29,17 27,28 20,30 13,28" fill="#FFFFFF" />
      <polygon points="20,13 29,17 27,28 20,30" fill="#F2F6F3" />
      <polygon points="13.5,19 18,19.5 17,23.5 14,22.8" fill="#243128" />
      <polygon points="26.5,19 22,19.5 23,23.5 26,22.8" fill="#243128" />
      <circle cx="15.8" cy="21" r="0.9" fill="#FFFFFF" />
      <circle cx="24.2" cy="21" r="0.9" fill="#FFFFFF" />
      <polygon points="18.6,24.5 21.4,24.5 20,26.3" fill="#243128" />
    </svg>
  </span>
</template>

<style scoped>
.ego-avatar {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: none;
  border-radius: 999px;
  overflow: hidden;
  box-shadow: inset 0 0 0 1px rgba(17, 46, 30, 0.08);
}
.ego-avatar svg {
  width: 100%;
  height: 100%;
  display: block;
}
</style>

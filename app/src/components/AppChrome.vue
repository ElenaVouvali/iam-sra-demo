<script setup>
// Mode B header + EU footer around every page (iamcc-ui components.md "Chrome"; spec §4).
// "Back to hub" opens the hub tools list in a new tab: there is no /tools/iam-iq hub page yet.
import { toolsLink } from '@/router'
import { useRoute } from 'vue-router'
const route = useRoute()
</script>

<template>
  <div class="iq" :class="{ 'chat-shell': route.meta.chat, 'chat-workspace-shell': route.name === 'chat' }">
    <a class="skip" href="#main">Skip to content</a>
    <header class="tool-header">
      <RouterLink :to="route.meta.chat ? '/chat' : toolsLink" aria-label="IAM-SRA home" style="display: contents">
        <svg class="logo" viewBox="0 0 1781.34 333.04" role="img" aria-label="IAM-CC"><use href="/brand/icons.svg#iamcc-logo" /></svg>
      </RouterLink>
      <span class="divider" aria-hidden="true"></span>
      <span class="name">IAM-SRA</span>
      <a v-if="!route.meta.chat" class="back" href="https://hub.iamcc.eu/tools" target="_blank" rel="noopener">Back to hub</a>
    </header>

    <main id="main" tabindex="-1"><slot /></main>

    <footer class="tool-footer">
      <div class="eu">
        <img src="/brand/eu-emblem.svg" alt="Funded by the European Union" />
        <p>Funded by the European Union under Grant Agreement No 101271620. Views and opinions expressed are those of the author(s) only and do not necessarily reflect those of the European Union or the granting authority. Neither the European Union nor the granting authority can be held responsible for them.</p>
      </div>
      <div class="credit">IAM-SRA · <RouterLink to="/privacy">Privacy</RouterLink></div>
    </footer>
  </div>
</template>

<style scoped>
.chat-shell .tool-header{min-height:3.2rem;padding-block:.4rem}.chat-shell .tool-footer{padding-block:.4rem;font-size:.7rem}.chat-shell .tool-footer .eu img{width:3.5rem}.chat-shell .tool-footer .eu p{font-size:.65rem;line-height:1.2}.chat-shell .tool-footer .credit{font-size:.65rem}
.skip { position: absolute; left: -999rem; }
.skip:focus { left: var(--sp4); top: var(--sp2); z-index: 10; background: var(--c-surface); padding: var(--sp2) var(--sp3); border-radius: var(--r-sm); outline: var(--ring) solid var(--ring-coral); }
main:focus { outline: none; }
.chat-shell .tool-footer .eu { min-width: 0; max-width: 100%; }
.chat-shell .tool-footer .eu img { max-width: 100%; height: auto; width: min(12rem, 100%); }
.chat-shell .tool-footer .eu p { min-width: 0; overflow-wrap: anywhere; }
.chat-workspace-shell{height:100dvh;min-height:0;overflow:hidden}
.chat-workspace-shell>main{display:flex;flex:1;min-height:0;min-width:0;padding:0;overflow:hidden}
.chat-workspace-shell>.tool-header,.chat-workspace-shell>.tool-footer{flex:0 0 auto}
</style>

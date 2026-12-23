/* Live Translate - PWA bootstrap, install button and server update checks.
 *
 * Registers the service worker that serves this app (in Docker and the
 * desktop host, the self-hosted/offline server that delivered the page) and
 * keeps checking that same origin for a newer shell. When an update is waiting,
 * the header shows "Update app"; clicking it asks the waiting worker to take
 * over and reloads once the new worker controls the page.
 *
 * Kept external so it works under the app's Content-Security-Policy
 * (script-src 'self').
 */
(function () {
  'use strict';

  var installBtn = null;
  var updateBtn = null;
  var deferredPrompt = null;
  var registration = null;
  var waitingWorker = null;
  var updateReady = false;
  var applyingUpdate = false;
  var reloading = false;
  var noticeShown = false;
  var hadController = false;
  var controllerWatched = false;
  var registrationInFlight = false;
  var checkTimer = null;

  function isStandalone() {
    try {
      if (window.matchMedia && window.matchMedia('(display-mode: standalone)').matches) return true;
      if (window.matchMedia && window.matchMedia('(display-mode: window-controls-overlay)').matches) return true;
      return window.navigator.standalone === true;
    } catch (e) {
      return false;
    }
  }

  function updateCheckMinutes() {
    var meta = document.querySelector('meta[name="lt-pwa-update-check"]');
    var minutes = meta ? parseInt(meta.getAttribute('content'), 10) : 15;
    if (!isFinite(minutes) || minutes < 1) minutes = 15;
    return minutes;
  }

  function notify(message, type, duration) {
    if (typeof window.showToast === 'function') {
      window.showToast(message, type || 'info', duration || 5000);
      return;
    }
    var root = document.getElementById('toastContainer');
    if (!root) return;
    var toast = document.createElement('div');
    toast.className = 'toast ' + (type || 'info');
    toast.textContent = message;
    root.appendChild(toast);
    setTimeout(function () { toast.remove(); }, duration || 5000);
  }

  function manualInstructions() {
    var ua = navigator.userAgent || '';
    var ios = /iPad|iPhone|iPod/.test(ua)
      || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
    if (ios) {
      return 'On iPhone or iPad: tap the Share button, then Add to Home Screen.';
    }
    if (/Edg\//.test(ua)) {
      return 'In Edge: open the ... menu, then Apps, then Install this site as an app.';
    }
    if (/Chrome|Chromium/.test(ua)) {
      return 'In Chrome: open the menu (three dots), then Install app, or use the install icon in the address bar.';
    }
    if (/Safari\//.test(ua) && !/Chrome|Chromium|Android/.test(ua)) {
      return 'In Safari on macOS: choose File, then Add to Dock.';
    }
    return 'Use your browser\u2019s Install app or Add to Home Screen option.';
  }

  function syncInstall() {
    if (!installBtn) return;
    var standalone = isStandalone();
    installBtn.hidden = standalone || !('serviceWorker' in navigator);
    installBtn.title = deferredPrompt
      ? 'Install Live Translate as an app. Works offline and updates from this server when reachable.'
      : 'Install Live Translate as an app (shows your browser\u2019s install steps). Works offline and updates from this server when reachable.';
  }

  function syncUpdate() {
    if (!updateBtn) return;
    updateBtn.hidden = !updateReady;
    updateBtn.disabled = applyingUpdate;
    updateBtn.setAttribute('aria-busy', applyingUpdate ? 'true' : 'false');
  }

  function announceInstalled() {
    if (noticeShown) return;
    noticeShown = true;
    notify('Live Translate installed. It will check this server for updates whenever it is reachable.', 'success', 7000);
  }

  function onInstallClick() {
    if (isStandalone()) {
      syncInstall();
      return;
    }
    if (!deferredPrompt || typeof deferredPrompt.prompt !== 'function') {
      notify(manualInstructions(), 'info', 9000);
      return;
    }

    var promptEvent = deferredPrompt;
    deferredPrompt = null;
    if (installBtn) installBtn.disabled = true;

    Promise.resolve()
      .then(function () { return promptEvent.prompt(); })
      .then(function () { return promptEvent.userChoice; })
      .then(function (choice) {
        if (choice && choice.outcome === 'accepted') {
          announceInstalled();
        } else {
          notify('Install cancelled. You can install Live Translate anytime from this button.', 'info', 4500);
        }
      })
      .catch(function () {
        notify(manualInstructions(), 'info', 9000);
      })
      .finally(function () {
        if (installBtn) {
          installBtn.disabled = false;
          syncInstall();
        }
      });
  }

  function reloadForUpdate() {
    if (reloading) return;
    reloading = true;
    window.location.reload();
  }

  function markUpdateReady(worker) {
    if (!worker) return;
    waitingWorker = worker;
    if (!navigator.serviceWorker || !navigator.serviceWorker.controller) return;
    if (updateReady) return;
    updateReady = true;
    syncUpdate();
    notify('An update is available from this server. Use Update app to apply it.', 'info', 6500);
  }

  function watchWorker(worker) {
    if (!worker) return;
    var check = function () {
      if (worker.state === 'installed' && navigator.serviceWorker.controller) {
        markUpdateReady(worker);
      }
    };
    worker.addEventListener('statechange', check);
    check();
  }

  function applyUpdate() {
    if (applyingUpdate) return;
    var worker = waitingWorker || (registration && registration.waiting);
    if (!worker) {
      if (updateReady && registration && registration.active) {
        applyingUpdate = true;
        syncUpdate();
        reloadForUpdate();
        return;
      }
      checkForUpdate(true);
      return;
    }
    applyingUpdate = true;
    syncUpdate();
    worker.postMessage({ type: 'SKIP_WAITING' });
    // Fallback if this browser does not deliver controllerchange promptly.
    setTimeout(function () {
      if (applyingUpdate) reloadForUpdate();
    }, 4000);
  }

  function waitForWorkerInstall(worker) {
    if (!worker || worker.state === 'installed' || worker.state === 'redundant') {
      return Promise.resolve();
    }
    return new Promise(function (resolve) {
      var finished = false;
      var finish = function () {
        if (finished) return;
        finished = true;
        clearTimeout(timer);
        worker.removeEventListener('statechange', onState);
        resolve();
      };
      var onState = function () {
        if (worker.state === 'installed' || worker.state === 'redundant') finish();
      };
      var timer = setTimeout(finish, 15000);
      worker.addEventListener('statechange', onState);
    });
  }

  function checkForUpdate(manual) {
    if (!('serviceWorker' in navigator)) {
      return Promise.resolve(false);
    }
    if (navigator.onLine === false) {
      if (manual) {
        notify('You are offline. Updates will be checked when this server is reachable again.', 'info', 5000);
      }
      return Promise.resolve(false);
    }
    var pending = registration && typeof registration.update === 'function'
      ? registration.update()
      : Promise.resolve();
    return Promise.resolve(pending)
      .then(function () {
        return waitForWorkerInstall(registration && registration.installing);
      })
      .then(function () {
        if (registration && registration.waiting) {
          markUpdateReady(registration.waiting);
          return true;
        }
        if (manual) {
          notify('Live Translate is up to date.', 'info', 3500);
        }
        return false;
      })
      .catch(function () {
        if (manual) {
          notify('Could not reach the server for updates. It will retry when online.', 'warning', 6000);
        }
        return false;
      });
  }

  function scheduleUpdateChecks() {
    if (checkTimer) clearInterval(checkTimer);
    checkTimer = setInterval(function () {
      if (document.visibilityState === 'visible') checkForUpdate(false);
    }, updateCheckMinutes() * 60 * 1000);

    document.addEventListener('visibilitychange', function () {
      if (document.visibilityState === 'visible') checkForUpdate(false);
    });
    window.addEventListener('online', function () {
      if (!registration) {
        registerServiceWorker();
        return;
      }
      checkForUpdate(false);
    });
  }

  function registerServiceWorker() {
    if (!('serviceWorker' in navigator) || registration || registrationInFlight) return;
    registrationInFlight = true;

    hadController = !!navigator.serviceWorker.controller;
    if (!controllerWatched) {
      controllerWatched = true;
      navigator.serviceWorker.addEventListener('controllerchange', function () {
        if (!hadController) {
          hadController = true;
          return;
        }
        reloadForUpdate();
      });
    }

    // Resolve against this origin so an installed PWA always checks the
    // self-hosted/offline server that served it for newer app-shell versions.
    var updateUrl = new URL('/sw.js', window.location.origin).href;
    navigator.serviceWorker
      .register(updateUrl, { scope: '/', updateViaCache: 'none' })
      .then(function (reg) {
        registration = reg;
        registrationInFlight = false;
        reg.addEventListener('updatefound', function () {
          watchWorker(reg.installing);
        });
        if (reg.waiting) markUpdateReady(reg.waiting);
        return reg.update().catch(function () {});
      })
      .catch(function (err) {
        registrationInFlight = false;
        console.error('Service worker registration failed:', err);
      });
  }

  function init() {
    installBtn = document.getElementById('pwaInstallBtn');
    updateBtn = document.getElementById('pwaUpdateBtn');

    if (installBtn) {
      installBtn.addEventListener('click', onInstallClick);
      syncInstall();
    }
    if (updateBtn) {
      updateBtn.addEventListener('click', applyUpdate);
      syncUpdate();
    }

    try {
      var media = window.matchMedia('(display-mode: standalone)');
      var onDisplayModeChange = function () { syncInstall(); };
      if (media.addEventListener) media.addEventListener('change', onDisplayModeChange);
      else if (media.addListener) media.addListener(onDisplayModeChange);
    } catch (e) { /* matchMedia is optional */ }

    scheduleUpdateChecks();
  }

  window.addEventListener('beforeinstallprompt', function (event) {
    event.preventDefault();
    deferredPrompt = event;
    syncInstall();
  });

  window.addEventListener('appinstalled', function () {
    deferredPrompt = null;
    syncInstall();
    announceInstalled();
  });

  window.LT_PWA = {
    checkForUpdate: function () { return checkForUpdate(true); },
    applyUpdate: applyUpdate
  };

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }

  if ('serviceWorker' in navigator) {
    window.addEventListener('load', registerServiceWorker);
  }
})();

/**
 * EventEase – Interactive 6-Digit Email OTP Authentication Controller
 * Supports registration & login OTP flows, paste, keyboard nav, 60s cooldown, and GSAP transitions.
 */

(function () {
  "use strict";

  const prefersReducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  function getCsrfToken() {
    const meta = document.querySelector('meta[name="csrf-token"]');
    if (meta && meta.content) return meta.content;
    const input = document.querySelector('input[name="csrf_token"]');
    return input ? input.value : "";
  }

  function setStatus(box, type, message) {
    if (!box) return;
    if (!message) {
      box.classList.add("d-none");
      box.classList.remove("is-error", "is-success");
      box.textContent = "";
      return;
    }
    box.classList.remove("d-none", "is-error", "is-success");
    box.classList.add(type === "success" ? "is-success" : "is-error");
    box.textContent = message;
  }

  function setButtonLoading(btn, loading, loadingLabel) {
    if (!btn) return;
    if (loading) {
      if (!btn.dataset.originalHtml) {
        btn.dataset.originalHtml = btn.innerHTML;
      }
      btn.disabled = true;
      btn.innerHTML = `<span class="otp-spinner" aria-hidden="true"></span><span>${loadingLabel}</span>`;
    } else {
      btn.disabled = false;
      if (btn.dataset.originalHtml) {
        btn.innerHTML = btn.dataset.originalHtml;
      }
      if (window.lucide && typeof window.lucide.createIcons === "function") {
        window.lucide.createIcons();
      }
    }
  }

  function initOtpWidget(config) {
    const stepOneEl = document.getElementById(config.stepOneId);
    const stepTwoEl = document.getElementById(config.stepTwoId);
    const primaryForm = document.getElementById(config.primaryFormId);
    const verifyForm = document.getElementById(config.verifyFormId);
    const sendBtn = document.getElementById(config.sendBtnId);
    const verifyBtn = document.getElementById(config.verifyBtnId);
    const resendBtn = document.getElementById(config.resendBtnId);
    const editBtn = document.getElementById(config.editBtnId);
    const statusBox = document.getElementById(config.statusBoxId);
    const otpStatusBox = document.getElementById(config.otpStatusBoxId);
    const maskedEmailEl = document.getElementById(config.maskedEmailId);
    const timerEl = document.getElementById(config.timerId);
    const otpInputs = Array.from(document.querySelectorAll(`#${config.verifyFormId} .otp-digit-input`));

    if (!primaryForm || !verifyForm || otpInputs.length !== 6) return;

    let currentOtpId = "";
    let currentEmail = "";
    let countdownTimer = null;

    function getEnteredOtp() {
      return otpInputs.map((inp) => inp.value.trim()).join("");
    }

    function clearOtpInputs() {
      otpInputs.forEach((inp) => {
        inp.value = "";
        inp.classList.remove("is-filled");
      });
    }

    function startCooldown(seconds) {
      if (countdownTimer) clearInterval(countdownTimer);
      let remaining = parseInt(seconds || 60, 10);
      if (remaining <= 0) remaining = 60;

      const render = () => {
        if (remaining > 0) {
          resendBtn.disabled = true;
          resendBtn.style.opacity = "0.55";
          timerEl.textContent = `Resend in ${remaining}s`;
        } else {
          clearInterval(countdownTimer);
          countdownTimer = null;
          resendBtn.disabled = false;
          resendBtn.style.opacity = "1";
          timerEl.textContent = "Ready";
        }
      };

      render();
      countdownTimer = setInterval(() => {
        remaining -= 1;
        render();
      }, 1000);
    }

    function showOtpStep(maskedEmail, cooldown) {
      if (maskedEmailEl) maskedEmailEl.textContent = maskedEmail || "your registered email";
      stepOneEl.classList.add("d-none");
      stepTwoEl.classList.remove("d-none");
      clearOtpInputs();
      setStatus(otpStatusBox, "", "");
      startCooldown(cooldown || 60);

      if (!prefersReducedMotion && window.gsap) {
        gsap.fromTo(
          stepTwoEl,
          { y: 18, opacity: 0 },
          { y: 0, opacity: 1, duration: 0.4, ease: "power2.out" }
        );
      }
      setTimeout(() => otpInputs[0].focus(), 60);
    }

    function showStepOne() {
      if (countdownTimer) clearInterval(countdownTimer);
      stepTwoEl.classList.add("d-none");
      stepOneEl.classList.remove("d-none");
      setStatus(otpStatusBox, "", "");
      if (!prefersReducedMotion && window.gsap) {
        gsap.fromTo(
          stepOneEl,
          { y: 12, opacity: 0 },
          { y: 0, opacity: 1, duration: 0.35, ease: "power2.out" }
        );
      }
    }

    // 6-box input navigation, backspace, and full-OTP paste
    otpInputs.forEach((input, idx) => {
      input.addEventListener("input", (e) => {
        const digits = (e.target.value || "").replace(/\D/g, "");
        if (digits.length > 1) {
          digits.slice(0, 6).split("").forEach((ch, offset) => {
            if (otpInputs[offset]) {
              otpInputs[offset].value = ch;
              otpInputs[offset].classList.add("is-filled");
            }
          });
          const focusIdx = Math.min(5, digits.length - 1);
          otpInputs[focusIdx].focus();
          return;
        }

        input.value = digits;
        if (digits) {
          input.classList.add("is-filled");
          if (idx < 5) otpInputs[idx + 1].focus();
        } else {
          input.classList.remove("is-filled");
        }
      });

      input.addEventListener("keydown", (e) => {
        if (e.key === "Backspace") {
          if (!input.value && idx > 0) {
            otpInputs[idx - 1].value = "";
            otpInputs[idx - 1].classList.remove("is-filled");
            otpInputs[idx - 1].focus();
            e.preventDefault();
          } else {
            input.classList.remove("is-filled");
          }
        } else if (e.key === "ArrowLeft" && idx > 0) {
          otpInputs[idx - 1].focus();
          e.preventDefault();
        } else if (e.key === "ArrowRight" && idx < 5) {
          otpInputs[idx + 1].focus();
          e.preventDefault();
        }
      });

      input.addEventListener("paste", (e) => {
        const pasted = (e.clipboardData || window.clipboardData).getData("text") || "";
        const digits = pasted.replace(/\D/g, "");
        if (!digits) return;
        e.preventDefault();
        digits.slice(0, 6).split("").forEach((ch, offset) => {
          if (otpInputs[offset]) {
            otpInputs[offset].value = ch;
            otpInputs[offset].classList.add("is-filled");
          }
        });
        const nextFocus = Math.min(5, digits.length);
        otpInputs[nextFocus].focus();
      });
    });

    async function requestOtp(isResend = false) {
      const formData = new FormData(primaryForm);
      const payload = Object.fromEntries(formData.entries());

      if (isResend) {
        setButtonLoading(resendBtn, true, "Sending...");
      } else {
        setButtonLoading(sendBtn, true, "Sending OTP...");
        setStatus(statusBox, "", "");
      }

      try {
        const res = await fetch(config.sendEndpoint, {
          method: "POST",
          credentials: "same-origin",
          headers: {
            "Content-Type": "application/json",
            "X-CSRF-Token": getCsrfToken(),
          },
          body: JSON.stringify(payload),
        });
        const data = await res.json();

        if (!res.ok || !data.success) {
          if (isResend) {
            setStatus(otpStatusBox, "error", data.message || "Could not resend OTP.");
            if (data.retry_after) startCooldown(data.retry_after);
          } else {
            setStatus(statusBox, "error", data.message || "Unable to send verification code.");
            if (res.status === 429 && data.retry_after) {
              // If an active OTP already exists in cooldown window, still allow user into OTP panel
              if (currentOtpId) showOtpStep(maskedEmailEl ? maskedEmailEl.textContent : "", data.retry_after);
            }
          }
          return;
        }

        if (data.bypass_otp || data.redirect_url) {
          setStatus(statusBox, "success", data.message || "Signed in! Redirecting...");
          window.location.href = data.redirect_url || "/student/dashboard";
          return;
        }

        currentOtpId = data.otp_id || "";
        currentEmail = payload.email || "";

        if (isResend) {
          clearOtpInputs();
          setStatus(otpStatusBox, "success", data.message || "A new verification code has been sent.");
          startCooldown(data.cooldown || 60);
          otpInputs[0].focus();
        } else {
          showOtpStep(data.masked_email, data.cooldown || 60);
          setStatus(otpStatusBox, "success", data.message);
        }
      } catch (_err) {
        const target = isResend ? otpStatusBox : statusBox;
        setStatus(target, "error", "Network error while contacting server. Please try again.");
      } finally {
        if (isResend) {
          setButtonLoading(resendBtn, false);
        } else {
          setButtonLoading(sendBtn, false);
        }
      }
    }

    primaryForm.addEventListener("submit", (e) => {
      e.preventDefault();
      requestOtp(false);
    });

    resendBtn.addEventListener("click", () => {
      if (!resendBtn.disabled) {
        requestOtp(true);
      }
    });

    if (editBtn) {
      editBtn.addEventListener("click", showStepOne);
    }

    verifyForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const otpCode = getEnteredOtp();
      if (!/^\d{6}$/.test(otpCode)) {
        setStatus(otpStatusBox, "error", "Please enter all 6 numeric digits from your email.");
        const firstEmpty = otpInputs.find((inp) => !inp.value);
        if (firstEmpty) firstEmpty.focus();
        return;
      }

      setButtonLoading(verifyBtn, true, "Verifying...");
      setStatus(otpStatusBox, "", "");

      try {
        const res = await fetch(config.verifyEndpoint, {
          method: "POST",
          credentials: "same-origin",
          headers: {
            "Content-Type": "application/json",
            "X-CSRF-Token": getCsrfToken(),
          },
          body: JSON.stringify({
            otp: otpCode,
            otp_id: currentOtpId,
            email: currentEmail,
          }),
        });
        const data = await res.json();

        if (!res.ok || !data.success) {
          setStatus(otpStatusBox, "error", data.message || "Verification failed.");
          if (!prefersReducedMotion && window.gsap) {
            gsap.fromTo(
              "#"+config.verifyFormId+" .otp-digit-grid",
              { x: -6 },
              { x: 0, duration: 0.35, ease: "elastic.out(1, 0.3)" }
            );
          }
          return;
        }

        setStatus(otpStatusBox, "success", data.message || "Verified! Redirecting...");
        window.location.href = data.redirect_url || "/";
      } catch (_err) {
        setStatus(otpStatusBox, "error", "Network error while verifying OTP. Please try again.");
      } finally {
        setButtonLoading(verifyBtn, false);
      }
    });
  }

  document.addEventListener("DOMContentLoaded", () => {
    if (document.getElementById("signupOtpVerifyForm")) {
      initOtpWidget({
        stepOneId: "signupStepOne",
        stepTwoId: "signupStepTwo",
        primaryFormId: "signupDetailsForm",
        verifyFormId: "signupOtpVerifyForm",
        sendBtnId: "signupSendOtpBtn",
        verifyBtnId: "signupVerifyOtpBtn",
        resendBtnId: "signupResendOtpBtn",
        editBtnId: "signupBackToFormBtn",
        statusBoxId: "signupFormStatus",
        otpStatusBoxId: "signupOtpStatus",
        maskedEmailId: "signupMaskedEmail",
        timerId: "signupResendTimer",
        sendEndpoint: "/auth/send-registration-otp",
        verifyEndpoint: "/auth/verify-registration-otp",
      });
    }

    if (document.getElementById("loginOtpVerifyForm")) {
      initOtpWidget({
        stepOneId: "loginStepOne",
        stepTwoId: "loginStepTwo",
        primaryFormId: "loginCredentialsForm",
        verifyFormId: "loginOtpVerifyForm",
        sendBtnId: "loginSendOtpBtn",
        verifyBtnId: "loginVerifyOtpBtn",
        resendBtnId: "loginResendOtpBtn",
        editBtnId: "loginBackToFormBtn",
        statusBoxId: "loginFormStatus",
        otpStatusBoxId: "loginOtpStatus",
        maskedEmailId: "loginMaskedEmail",
        timerId: "loginResendTimer",
        sendEndpoint: "/auth/send-login-otp",
        verifyEndpoint: "/auth/verify-login-otp",
      });
    }
  });
})();

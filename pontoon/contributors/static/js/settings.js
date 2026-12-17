$(function () {
  const menuItems = $('#main .menu.left-column li');
  const sections = $('#main form > section').toArray();
  let followScroll = true;

  function select(id) {
    menuItems.each(function () {
      $(this).toggleClass('selected', this.firstElementChild.hash === `#${id}`);
    });
  }

  menuItems.find('a').on('click', function (e) {
    e.preventDefault();
    const id = this.hash.slice(1);
    select(id);
    history.replaceState(null, '', this.hash);

    // A section near the bottom can't scroll to the top, so don't let the
    // scroll position move the selection until this scroll is over
    followScroll = false;
    $(window).one('scrollend', () => (followScroll = true));
    setTimeout(() => (followScroll = true), 1000);
    const reduceMotion = window.matchMedia(
      '(prefers-reduced-motion: reduce)',
    ).matches;
    document
      .getElementById(id)
      .scrollIntoView({ behavior: reduceMotion ? 'auto' : 'smooth' });
  });

  function followSections() {
    if (!followScroll) {
      return;
    }
    const atBottom =
      window.innerHeight + window.scrollY >=
      document.documentElement.scrollHeight - 2;
    let current = sections[0];
    for (const section of sections) {
      if (section.getBoundingClientRect().top <= 100) {
        current = section;
      }
    }
    select(atBottom ? sections.at(-1).id : current.id);
  }

  $(window).on('scroll', followSections);
  if (window.location.hash) {
    select(window.location.hash.slice(1));
  } else {
    followSections();
  }

  $('.field .input')
    .unbind('keydown.pontoon')
    .bind('keydown.pontoon', function (e) {
      if (e.which === 13) {
        $(this).trigger('blur');
        return false;
      }
    });

  $('.field .input').on('blur', function (e) {
    e.preventDefault();

    const self = $(this);
    const value = self.val().trim();
    const attribute = this.dataset.attribute;
    const originalValue = this.dataset.originalValue || '';

    if (value === originalValue) {
      self.parents('.field').find('.errorlist').empty();

      if (attribute === 'contact_email') {
        if (value !== '') {
          self.parents('.field').find('.help').addClass('hide');
          self.parents('.field').find('.verify').removeClass('hide');
        } else {
          self.parents('.field').find('.help').removeClass('hide');
          self.parents('.field').find('.verify').addClass('hide');
        }
      }
      return;
    }

    this.dataset.originalValue = value;
    $.ajax({
      url: '/user/attributes/field/',
      type: 'POST',
      data: {
        csrfmiddlewaretoken: $('body').data('csrf'),
        [attribute]: value,
      },
      success() {
        // contact_email special case
        if (attribute === 'contact_email') {
          if (value !== '') {
            self.parents('.field').find('.help').addClass('hide');
            self.parents('.field').find('.verify').removeClass('hide');
          } else {
            self.parents('.field').find('.help').removeClass('hide');
            self.parents('.field').find('.verify').addClass('hide');
          }
        }

        self.parents('.field').find('.errorlist').empty();
        const message = 'Settings saved.';
        Pontoon.endLoader(message);
      },
      error: (response) => {
        this.dataset.originalValue = originalValue;
        // contact_email special case
        if (attribute === 'contact_email') {
          self.parents('.field').find('.help').addClass('hide');
          self.parents('.field').find('.verify').addClass('hide');
        }

        const errorContainer = self.parents('.field').find('.errorlist');
        errorContainer.empty();
        for (const error of Object.values(response.responseJSON.errors)) {
          errorContainer.append($('<p>').text(error.join(', ')));
        }
      },
    });
  });

  function saveLocalesOrder() {
    const selectedLocales = $('.multiple-item-selector .item.selected')
      .find('input[type=hidden]')
      .val();

    $.ajax({
      url: '/user/attributes/selector/',
      type: 'POST',
      data: {
        csrfmiddlewaretoken: $('body').data('csrf'),
        locales_order: selectedLocales,
      },
      success() {
        const message = 'Settings saved.';
        Pontoon.endLoader(message);
      },
      error(request) {
        if (request.responseText === 'error') {
          Pontoon.endLoader('Oops, something went wrong.', 'error');
        } else {
          Pontoon.endLoader(request.responseText, 'error');
        }
      },
    });
  }

  $('body').on(
    'click',
    '.multiple-item-selector .item.select li',
    saveLocalesOrder,
  );

  $('body').on('click', '.multiple-item-selector .move-all', saveLocalesOrder);

  // Handle toggle buttons
  $('.toggle-button button').click(function (e) {
    e.preventDefault();

    const self = $(this);

    // Theme toggle is handled separately
    if (self.parents('.appearance').length) {
      return;
    }

    if (self.is('.active')) {
      return;
    }

    const attribute = self.data('attribute');
    const value = self.val();

    $.ajax({
      url: '/user/attributes/toggle/',
      type: 'POST',
      data: {
        csrfmiddlewaretoken: $('body').data('csrf'),
        attribute: attribute,
        value: value,
      },
      success() {
        self.addClass('active');
        self.siblings().removeClass('active');

        const label = self.parents('.field').find('.toggle-label').text();

        let message = `${label} set to ${value}.`;
        if (self.parents('section.data-visibility').length) {
          message = `${label} visibility set to ${value}.`;
        }
        Pontoon.endLoader(message);
      },
      error(request) {
        if (request.responseText === 'error') {
          Pontoon.endLoader('Oops, something went wrong.', 'error');
        } else {
          Pontoon.endLoader(request.responseText, 'error');
        }
      },
    });
  });

  $('.generate-token-btn').click(function (e) {
    e.preventDefault();

    const csrfmiddlewaretoken = $('input[name="csrfmiddlewaretoken"]').val();

    $.ajax({
      url: '/generate-token/',
      type: 'POST',
      data: {
        name: $('.token-name-input').val(),
        csrfmiddlewaretoken: csrfmiddlewaretoken,
      },
      success(response) {
        if (response.status !== 'success') {
          Pontoon.endLoader('Oops, something went wrong.', 'error');
          return;
        }

        const newTokenHTML = `
        <li class="token-card created controls clearfix" data-token-id="${response.data['new_token_id']}">
            <div class="token-header">
              <span class="token-name">${response.data['new_token_name']}</span>
              <div class="right">
                <div class="status active">
                  <span class="icon fas fa-check-circle"></span>
                  <span class="title">Status:</span>
                  <span class="value">Active</span>
                </div>
                <button type="button" class="button delete-btn far fa-trash-alt" tabindex="-1" data-token-id="${response.data['new_token_id']}"></button>
              </div>
            </div>
            <div class="token-info-container">
              <div class="token-info">
                <span class="icon fas fa-calendar-alt"></span>
                <span>Expires on:</span> 
                <span class="date">${response.data['new_token_expires_at']}</span>
              </div>
            </div>
            <div class="token-details">
              <input class="token-value" type="text" value="${response.data['new_token_secret']}" readonly></input>
              <button type="button" class="button copy-btn far fa-copy" tabindex="-1" data-clipboard-text="${response.data['new_token_secret']}" ></button>
            </div>
            <p class="copy-message">Make sure to copy your personal access token now as you will not be able to see it again.</p>
        </li>
        `;

        $('#pat-settings').find('.error-message').empty();
        $('.token-name-input').val('');
        $('.generate-token-btn').prop('disabled', true);
        $('.pat-list').append(newTokenHTML);
        Pontoon.endLoader('Token created.');
      },
      error(response) {
        const errorContainer = $('#pat-settings').find('.error-message');
        errorContainer.empty();

        for (const error of Object.values(response.responseJSON.errors)) {
          const errorMessages = error.join(', ');
          errorContainer.append($('<p>').text(errorMessages));
        }
      },
    });
  });

  $(document).on('click', '.delete-btn', function (e) {
    e.preventDefault();

    const tokenId = $(this).data('token-id');
    const csrfmiddlewaretoken = $('input[name="csrfmiddlewaretoken"]').val();

    $.ajax({
      url: `/delete-token/${tokenId}/`,
      type: 'POST',
      data: {
        csrfmiddlewaretoken: csrfmiddlewaretoken,
      },
      success(response) {
        if (response.status === 'success') {
          $(`li[data-token-id="${tokenId}"]`).remove();
        }
      },
      error() {
        Pontoon.endLoader('Oops, something went wrong.', 'error');
      },
    });
  });

  const clipboard = new Clipboard('.copy-btn');

  clipboard.on('success', function () {
    $('.clipboard-success').remove();
    Pontoon.endLoader('Token copied.');
  });

  $(document).on('click', '.copy-btn', function (e) {
    e.preventDefault();
  });

  $('.token-name-input').on('input', function () {
    $('.generate-token-btn').prop('disabled', $(this).val().trim() === '');
  });

  function updateEmailCheckbox(notificationCheckbox) {
    const emailCheckbox = notificationCheckbox.next('.check-box');
    const enabled = notificationCheckbox.is('.enabled');
    emailCheckbox.find('input').prop('disabled', !enabled);
    if (!enabled) {
      emailCheckbox.removeClass('enabled').find('input').prop('checked', false);
    }
  }

  $('.notifications .check-boxes .check-box:first-child').each(function () {
    updateEmailCheckbox($(this));
  });

  // Handle checkboxes
  $('.check-box input').on('change', function () {
    const input = this;
    const self = $(this).closest('.check-box');
    const value = input.checked;
    input.disabled = true;

    $.ajax({
      url: '/user/attributes/toggle/',
      type: 'POST',
      data: {
        csrfmiddlewaretoken: $('body').data('csrf'),
        attribute: self.data('attribute'),
        value: value,
      },
      success() {
        self.toggleClass('enabled', value);

        if (self.parents('.notifications').length && self.is(':first-child')) {
          updateEmailCheckbox(self);
        }

        Pontoon.endLoader('Settings saved.');
      },
      error(request) {
        input.checked = !value;

        if (request.responseText === 'error') {
          Pontoon.endLoader('Oops, something went wrong.', 'error');
        } else {
          Pontoon.endLoader(request.responseText, 'error');
        }
      },
      complete() {
        input.disabled = false;

        if (self.parents('.notifications').length && !self.is(':first-child')) {
          updateEmailCheckbox(self.prev('.check-box'));
        }
      },
    });
  });

  // Save custom homepage
  $('#homepage .locale .menu li:not(".no-match")').click(function () {
    const custom_homepage = $(this).find('.language').data('code');

    $.ajax({
      url: '/save-custom-homepage/',
      type: 'POST',
      data: {
        csrfmiddlewaretoken: $('body').data('csrf'),
        custom_homepage: custom_homepage,
      },
      success(data) {
        if (data === 'ok') {
          Pontoon.endLoader('Custom homepage saved.');
        }
      },
      error(request) {
        if (request.responseText === 'error') {
          Pontoon.endLoader('Oops, something went wrong.', 'error');
        } else {
          Pontoon.endLoader(request.responseText, 'error');
        }
      },
    });
  });

  // Save preferred source locale
  $('#preferred-locale .locale .menu li:not(".no-match")').click(function () {
    const preferred_source_locale = $(this).find('.language').data('code');

    $.ajax({
      url: '/save-preferred-source-locale/',
      type: 'POST',
      data: {
        csrfmiddlewaretoken: $('body').data('csrf'),
        preferred_source_locale: preferred_source_locale,
      },
      success(data) {
        if (data === 'ok') {
          Pontoon.endLoader('Preferred source locale saved.');
        }
      },
      error(request) {
        if (request.responseText === 'error') {
          Pontoon.endLoader('Oops, something went wrong.', 'error');
        } else {
          Pontoon.endLoader(request.responseText, 'error');
        }
      },
    });
  });

  $('.delete-user-btn').click(function (e) {
    e.preventDefault();

    if ($(this).is('.confirmed')) {
      const csrfmiddlewaretoken = $('input[name="csrfmiddlewaretoken"]').val();
      $.ajax({
        url: `/user/delete/`,
        type: 'POST',
        data: {
          csrfmiddlewaretoken: csrfmiddlewaretoken,
        },
        success() {
          window.location.href = '/';
        },
        error() {
          Pontoon.endLoader('Oops, something went wrong.', 'error');
        },
      });
    } else {
      $(this).addClass('confirmed').html('Are you sure?');
    }
  });
});

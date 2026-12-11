<picture>
  <source media="(prefers-color-scheme: dark)" srcset="custom_components/onetouch_select_plus_flex/brand/dark_logo.png">
  <img src="custom_components/onetouch_select_plus_flex/brand/logo.png" width="480" alt="OneTouch Select Plus Flex">
</picture>

# OneTouch Select Plus Flex для Home Assistant

Последнее сохранённое измерение глюкозы в **ммоль/л** и отдельный датчик
**времени замера**. Интеграция считывает записи из памяти прибора напрямую
через Bluetooth-адаптер сервера. После сопряжения пользуйтесь глюкометром
в любой комнате, где сервер принимает его сигнал.

[![Открыть OneTouch Select Plus Flex в Home Assistant Marketplace](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=BrainDeLook&repository=onetouch-select-plus-flex&category=integration)

[Релизы](https://github.com/BrainDeLook/onetouch-select-plus-flex/releases) · [Сообщить о проблеме](https://github.com/BrainDeLook/onetouch-select-plus-flex/issues)

## Установка

Понадобятся Home Assistant **2026.12.2 или новее** и работающая интеграция
**Bluetooth**. Обычная настройка использует встроенный или USB-адаптер
сервера с BlueZ. В Home Assistant Container
для локального адаптера предоставьте Core доступ к системной шине D-Bus.
[Настройка Bluetooth в Home Assistant](https://www.home-assistant.io/integrations/bluetooth/)

1. Откройте ссылку, добавьте репозиторий и нажмите **Установить**.
   Другой путь — **Настройки → Marketplace → Добавить по ссылке**.
   Укажите `https://github.com/BrainDeLook/onetouch-select-plus-flex`.
2. Если Marketplace попросит перезапустить Home Assistant, выполните
   перезапуск перед подключением глюкометра.

<details>
<summary>Установка из ZIP</summary>

Скопируйте папку `custom_components/onetouch_select_plus_flex` из ZIP в
`/config/custom_components/` на сервере Home Assistant и перезапустите HA.

</details>

## Подключение к адаптеру сервера

1. Включите глюкометр кнопкой **OK** рядом с Bluetooth-адаптером. Если
   на экране нет значка Bluetooth, нажмите **OK + ▲** одновременно.
2. Откройте **Настройки → Устройства и службы**. В разделе **Обнаружено**
   нажмите **Добавить** у OneTouch. Имя в эфире выглядит как **OneTouch MSN6**,
   где последние четыре символа соответствуют концу серийного номера.
   Если карточка ещё не появилась, нажмите **Добавить интеграцию → OneTouch
   Select Plus Flex** и выберите глюкометр из списка. Пункт **MAC** в этом
   списке позволяет указать адрес вручную.
3. Нажмите подтверждение подключения. Когда на дисплее глюкометра появятся
   шесть цифр, сразу введите их в форму Home Assistant. Если глюкометр уже
   сопряжён с этим адаптером, мастер пропустит ввод PIN.
4. Откройте устройство **OneTouch Select Plus Flex**. Сверьте датчики
   **Глюкоза** и **Время последнего замера** с записью на глюкометре.

## Проверка Bluetooth по квартире

После сопряжения отнесите глюкометр туда, где обычно измеряете глюкозу.
Включите его и проверьте датчик **Время последнего замера** в Home
Assistant после очередного измерения. Сервер проверяет свежие записи при
каждом пробуждении прибора, если принимает его сигнал. Для одного
сохранённого замера время на приборе и в HA должно совпадать.

Стены, металлические корпуса и расположение антенны влияют на дальность.
Если связь нестабильна, сначала проверьте, помогает ли более открытое
размещение сервера. USB-адаптер можно вынести на коротком удлинителе из-за
корпуса ПК или стойки.

<details>
<summary>Дополнительно — активный ESPHome-прокси для места без прямой связи</summary>

Этот вариант пригодится, если локальный адаптер сервера не видит OneTouch
в месте замеров. ESP32 подключается к глюкометру по Bluetooth и передаёт
ответы Home Assistant по домашней сети. Активный прокси требует отдельного
сопряжения с глюкометром. [ESPHome Bluetooth Proxy](https://esphome.io/components/bluetooth_proxy/)

1. Сохраните исходный YAML прокси. Временно добавьте параметры ниже в его
   конфигурацию, объединив существующие секции `api`, `esp32_ble`
   и `bluetooth_proxy` с примером. Оставьте существующие параметры сети,
   шифрования API, OTA и сканера `esp32_ble_tracker`.
2. Подставьте MAC своего глюкометра. Его можно увидеть в списке устройств
   при добавлении интеграции в HA. Обновите прошивку прокси по OTA.

```yaml
esp32_ble:
  io_capability: keyboard_only
  auth_req_mode: bond_mitm

bluetooth_proxy:
  active: false

ble_client:
  - mac_address: "AA:BB:CC:DD:EE:FF"
    id: onetouch_pairing
    on_connect:
      then:
        - lambda: 'id(onetouch_pairing)->pair();'
    on_passkey_request:
      then:
        - logger.log: "Enter the PIN shown on the OneTouch display in Home Assistant"

api:
  actions:
    - action: onetouch_pin
      variables:
        pin: int
      then:
        - ble_client.passkey_reply:
            id: onetouch_pairing
            passkey: !lambda 'return pin;'
```

3. В Home Assistant откройте **Инструменты разработчика → Действия**
   и найдите действие ESPHome, заканчивающееся на `onetouch_pin`.
   Включите глюкометр рядом с ESP32. Когда появится PIN, сразу введите его
   в поле `pin` и выполните действие. Проверьте в журнале ESPHome, что
   аутентификация прошла.
4. Верните исходную конфигурацию с `bluetooth_proxy.active: true` и обновите
   ESP32 по OTA. Ключи сопряжения сохраняются в памяти той же платы при
   обычном OTA. При полном сбросе памяти нужно повторить сопряжение.
5. Откройте настройку OneTouch в HA в месте, где сигнал глюкометра доступен
   прокси. Если интеграция уже добавлена, выберите **⋮ → Перенастроить**.
   Мастер использует локальный адаптер, когда тот видит глюкометр.
   При обнаружении через прокси подтвердите проверку чтения.

[Сопряжение BLE и ввод PIN в ESPHome](https://esphome.io/components/ble_client/#passkey-examples)

</details>

## Когда обновляется показание

При появлении Bluetooth-сигнала после паузы Home Assistant запрашивает
свежий результат из памяти глюкометра. Если прибор продолжает передавать
сигнал, интеграция проверяет новые записи каждые 30 секунд. Если замер
сделан вне зоны приёма, глюкометр хранит его в памяти. При следующем
подключении HA запросит последний доступный результат. Пока прибор
недоступен, датчики показывают последнее считанное значение и его время.

`measured_at` — время замера по часам глюкометра. Для верного отображения
установите на приборе время, соответствующее часовому поясу HA. График
Home Assistant пополняется в момент получения результата. При каждом
чтении интеграция проверяет до 15 последних записей и показывает самый
свежий результат без флагов ошибки.

## Если подключение прервалось

- **Глюкометра нет в списке.** Разместите его рядом с выбранным
  Bluetooth-приёмником, включите экран и проверьте значок Bluetooth.
  Ещё раз откройте мастер добавления, чтобы обновить список.
- **PIN исчез или не появился.** Включите экран и повторите подключение.
  Если телефон уже синхронизируется с глюкометром через OneTouch Reveal,
  временно выключите Bluetooth на телефоне и запустите сопряжение снова.
- **Сменили Bluetooth-адаптер или потеряли сопряжение.** В меню уже
  добавленной интеграции выберите **Перенастроить** и пройдите мастер.
  Идентификатор датчика и существующая история сохранятся.
- **В HA видно старое значение.** Посмотрите датчик **Время последнего
  замера**. Если после нового измерения время не изменилось, проверьте
  доступность выбранного приёмника и включите OneTouch в зоне его сигнала.

Локальный Bluetooth и чтение записей проверены на Select Plus Flex.
Вариант с ESPHome-прокси проверен на симуляции пути установки и чтения.
Для физической проверки нужна плата, сопряжённая с глюкометром.

## Протокол

- [AppiaGlucometers для Select Plus Flex](https://github.com/sivulich/AppiaGlucometers)
- [Описание пакетов BLE](https://github.com/sivulich/AppiaGlucometers/blob/0eb37ee240bc6ef13a867df2aa546407d92806e0/ONETOUCH-20-001B-EN.pdf)
- [Формат значения в общем протоколе OneTouch](https://github.com/NightscoutFoundation/xDrip/blob/master/app/src/main/java/com/eveningoutpost/dexdrip/glucosemeter/VerioHelper.java)

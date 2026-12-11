# OneTouch Select Plus Flex для Home Assistant

Интеграция соединяет **OneTouch Select Plus Flex** с Home Assistant по
Bluetooth LE. Она обнаруживает глюкометр, запрашивает PIN при первом
подключении и показывает последний замер в ммоль/л.

Для подключения нужны Home Assistant **2026.12.2 или новее** и локальный
Bluetooth-адаптер сервера с BlueZ. Подойдёт встроенный адаптер Home Assistant
OS или совместимый USB-адаптер. При установке в контейнер предоставьте
Home Assistant доступ к системной шине D-Bus. Мастер сопряжения работает
через локальный адаптер Linux. [Настройка Bluetooth в Home Assistant](https://www.home-assistant.io/integrations/bluetooth/)

## Установка через Home Assistant Marketplace

[![Открыть OneTouch Select Plus Flex в Home Assistant Marketplace](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=BrainDeLook&repository=onetouch-select-plus-flex&category=integration)

1. Откройте ссылку, добавьте репозиторий и нажмите **Установить**.
   Другой путь — **Настройки → Marketplace → Добавить по ссылке**.
   Укажите `https://github.com/BrainDeLook/onetouch-select-plus-flex`.
2. Если Marketplace попросит перезапустить Home Assistant, выполните
   перезапуск перед подключением глюкометра.

## Установка вручную

Скопируйте папку `custom_components/onetouch_select_plus_flex` из ZIP в
`/config/custom_components/` на сервере Home Assistant и перезапустите HA.

## Подключение глюкометра

1. Поднесите глюкометр к серверу. Включите его кнопкой **OK**. Если на
   экране нет значка Bluetooth, нажмите **OK + ▲** одновременно.
2. Откройте **Настройки → Устройства и службы**. В разделе **Обнаружено**
   нажмите **Добавить** у OneTouch. Имя в эфире выглядит как **OneTouch MSN6**,
   где последние четыре символа соответствуют концу серийного номера.
   Если карточка ещё не появилась, нажмите **Добавить интеграцию → OneTouch
   Select Plus Flex** и выберите глюкометр из списка. Пункт **MAC** в этом
   списке позволяет указать адрес вручную.
3. Нажмите подтверждение подключения. Когда на дисплее глюкометра появятся
   шесть цифр, сразу введите их в форму Home Assistant. Если глюкометр уже
   сопряжён с этим адаптером, мастер пропустит ввод PIN.
4. Откройте устройство **OneTouch Select Plus Flex** и датчик **Глюкоза**.
   Сверьте результат и время с последней записью на глюкометре.

## Когда обновляется показание

При появлении Bluetooth-сигнала после паузы Home Assistant запрашивает
свежий результат из памяти глюкометра. Если прибор продолжает передавать
сигнал, интеграция проверяет новые записи каждые 30 секунд. Когда прибор
недоступен, датчик сохраняет последнее считанное значение.

`measured_at` — время замера по часам глюкометра. Для верного отображения
установите на приборе время, соответствующее часовому поясу HA. График
Home Assistant пополняется в момент получения результата. При каждом
чтении интеграция проверяет до 15 последних записей и показывает самый
свежий результат без флагов ошибки.

## Если подключение прервалось

- **Глюкометра нет в списке.** Разместите его рядом с локальным
  Bluetooth-адаптером, включите экран и проверьте значок Bluetooth.
  Ещё раз откройте мастер добавления, чтобы обновить список.
- **PIN исчез или не появился.** Включите экран и повторите подключение.
  Если телефон уже синхронизируется с глюкометром через OneTouch Reveal,
  временно выключите Bluetooth на телефоне и запустите сопряжение снова.
- **Сменили Bluetooth-адаптер или потеряли сопряжение.** В меню уже
  добавленной интеграции выберите **Перенастроить** и пройдите мастер.
  Идентификатор датчика и существующая история сохранятся.

## Протокол

- [AppiaGlucometers для Select Plus Flex](https://github.com/sivulich/AppiaGlucometers)
- [Описание пакетов BLE](https://github.com/sivulich/AppiaGlucometers/blob/0eb37ee240bc6ef13a867df2aa546407d92806e0/ONETOUCH-20-001B-EN.pdf)
- [Формат значения в общем протоколе OneTouch](https://github.com/NightscoutFoundation/xDrip/blob/master/app/src/main/java/com/eveningoutpost/dexdrip/glucosemeter/VerioHelper.java)

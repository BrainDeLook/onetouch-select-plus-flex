# OneTouch Select Plus Flex для Home Assistant

Локальная интеграция для глюкометра **OneTouch Select Plus Flex**, версия 0.1.0.
Home Assistant соединяется с глюкометром по Bluetooth LE и читает последний
пригодный результат из его памяти. Устройство появляется в HA с датчиком
«Глюкоза» в ммоль/л. Атрибут `measured_at` содержит время замера по часам
глюкометра. Установите на приборе местное время, соответствующее часовому поясу HA.

Датчик запоминает результат, когда глюкометр выключен или вне зоны приёма.
История HA пополняется при синхронизации, а время самого измерения доступно
в атрибуте. Интеграция проверяет до 15 последних записей, пропускает записи
с флагами ошибки и публикует только одно показание за синхронизацию.

## Установка через Home Assistant Marketplace

[![Открыть OneTouch Select Plus Flex в Home Assistant Marketplace](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=BrainDeLook&repository=onetouch-select-plus-flex&category=integration)

Откройте ссылку и добавьте репозиторий в Marketplace. Можно также открыть
**Настройки → Marketplace → Добавить по ссылке** и вставить адрес
`https://github.com/BrainDeLook/onetouch-select-plus-flex`.
Установите интеграцию и перейдите к подключению глюкометра.

## Установка вручную

Скопируйте папку `custom_components/onetouch_select_plus_flex` из ZIP в
`/config/custom_components/` на сервере Home Assistant и перезапустите HA.

## Подключение глюкометра

1. Убедитесь, что в HA работает интеграция **Bluetooth**. Поднесите глюкометр
   к серверу и включите его. Если значка Bluetooth нет, нажмите одновременно
   **OK** и **▲**.
2. Откройте **Настройки → Устройства и службы**. Подтвердите обнаруженный
   **OneTouch Select Plus Flex** или добавьте интеграцию вручную и введите
   Bluetooth-адрес глюкометра из сканера BLE.
3. Дождитесь синхронизации и сравните значение и время в HA с сохранённым
   измерением на экране OneTouch. Затем проверьте, что при следующем обычном
   замере датчик обновляется автоматически.

### Если глюкометр требует PIN

Интеграция использует ключи сопряжения Bluetooth-адаптера. Если журнал HA
показывает ошибку авторизации, выполните первичное сопряжение в терминале,
у которого есть доступ к системному BlueZ сервера HA. Запустите
`bluetoothctl`. Выполните команды ниже по очереди, подставив адрес глюкометра.

```text
agent KeyboardOnly
default-agent
scan le
pair AA:BB:CC:DD:EE:FF
```

Введите PIN с экрана глюкометра, если его запросит `bluetoothctl`. После
сообщения об успешном сопряжении выполните `scan off` и `quit`. Если
телефон первым подключается к глюкометру, на время проверки отключите
Bluetooth на телефоне. Первый тест рассчитан на Bluetooth-адаптер сервера.

Версия 0.1.0 проверена на симуляции ответов. Сопряжение и показания с
физического прибора нужно проверить на месте.

## Протокол

- [AppiaGlucometers для Select Plus Flex](https://github.com/sivulich/AppiaGlucometers)
- [Описание пакетов BLE](https://github.com/sivulich/AppiaGlucometers/blob/0eb37ee240bc6ef13a867df2aa546407d92806e0/ONETOUCH-20-001B-EN.pdf)
- [Формат значения в общем протоколе OneTouch](https://github.com/NightscoutFoundation/xDrip/blob/master/app/src/main/java/com/eveningoutpost/dexdrip/glucosemeter/VerioHelper.java)

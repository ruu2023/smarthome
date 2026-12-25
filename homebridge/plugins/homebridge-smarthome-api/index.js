import { createAircon, createApi, createLight } from './controller.js';

const PLUGIN = 'homebridge-smarthome-api';
const PLATFORM = 'SmartHomeApi';
const COOL_TEMPERATURE = 26;
const HEAT_TEMPERATURE = 24;

class SmartHomePlatform {
  constructor(log, config, api) {
    this.log = log;
    this.api = api;
    this.cached = new Map();
    const token = process.env.SMARTHOME_TOKEN;
    if (!token) {
      log.error('SMARTHOME_TOKEN is not set; accessories are disabled');
      return;
    }
    this.send = createApi({ baseUrl: config.baseUrl ?? 'http://127.0.0.1:4567', token });
    api.on('didFinishLaunching', () => {
      this.setupLight();
      this.setupAircon();
    });
  }

  configureAccessory(accessory) {
    this.cached.set(accessory.UUID, accessory);
  }

  accessory(id, name) {
    const uuid = this.api.hap.uuid.generate(`${PLUGIN}:${id}`);
    let accessory = this.cached.get(uuid);
    if (!accessory) {
      accessory = new this.api.platformAccessory(name, uuid);
      this.api.registerPlatformAccessories(PLUGIN, PLATFORM, [accessory]);
    }
    const { Service, Characteristic } = this.api.hap;
    accessory.getService(Service.AccessoryInformation)
      .setCharacteristic(Characteristic.Manufacturer, 'smarthome')
      .setCharacteristic(Characteristic.Model, id)
      .setCharacteristic(Characteristic.SerialNumber, `smarthome-${id}`);
    return accessory;
  }

  // 失敗を HomeKit に伝え、Siri が「成功」と答えないようにする
  async apply(name, promise, accessory, refresh) {
    try {
      await promise;
      this.api.updatePlatformAccessories([accessory]);
      refresh();
    } catch (error) {
      this.log.error(`${name}: ${error.message}`);
      setTimeout(refresh, 500);
      const { HapStatusError, HAPStatus } = this.api.hap;
      throw new HapStatusError(HAPStatus.SERVICE_COMMUNICATION_FAILURE);
    }
  }

  setupLight() {
    const { Service, Characteristic: C } = this.api.hap;
    const accessory = this.accessory('light', '照明');
    const service = accessory.getService(Service.Lightbulb) ?? accessory.addService(Service.Lightbulb, '照明');
    const state = (accessory.context.state ??= {});
    const change = createLight({ api: this.send, state });
    const refresh = () => {
      service.updateCharacteristic(C.On, state.on);
      service.updateCharacteristic(C.Brightness, state.brightness);
    };
    const set = (patch) => this.apply('照明', change(patch), accessory, refresh);
    service.getCharacteristic(C.On).onGet(() => state.on).onSet((value) => set({ on: Boolean(value) }));
    service.getCharacteristic(C.Brightness).onGet(() => state.brightness).onSet((value) => set({ brightness: value }));
  }

  setupAircon() {
    const { Service, Characteristic: C } = this.api.hap;
    const accessory = this.accessory('aircon', 'エアコン');
    const service = accessory.getService(Service.HeaterCooler) ?? accessory.addService(Service.HeaterCooler, 'エアコン');
    const state = (accessory.context.state ??= {});
    const change = createAircon({
      api: this.send, state, onError: (error) => this.log.error(`エアコン(停止の再送): ${error.message}`),
    });
    const Current = C.CurrentHeaterCoolerState;
    const Target = C.TargetHeaterCoolerState;
    const current = () => {
      if (!state.active) return Current.INACTIVE;
      return state.mode === 'heat' ? Current.HEATING : Current.COOLING;
    };
    const target = () => (state.mode === 'heat' ? Target.HEAT : Target.COOL);
    // 室温センサーはないので、設定温度を表示する
    const temperature = () => (state.mode === 'heat' ? HEAT_TEMPERATURE : COOL_TEMPERATURE);
    const refresh = () => {
      service.updateCharacteristic(C.Active, state.active ? 1 : 0);
      service.updateCharacteristic(Current, current());
      service.updateCharacteristic(Target, target());
      service.updateCharacteristic(C.CurrentTemperature, temperature());
    };
    const set = (patch) => this.apply('エアコン', change(patch), accessory, refresh);
    service.getCharacteristic(Target)
      .updateValue(target())
      .setProps({ validValues: [Target.HEAT, Target.COOL] })
      .onGet(target)
      .onSet((value) => set({ mode: value === Target.HEAT ? 'heat' : 'cool' }));
    service.getCharacteristic(C.Active).onGet(() => (state.active ? 1 : 0)).onSet((value) => set({ active: value === 1 }));
    service.getCharacteristic(Current).onGet(current);
    service.getCharacteristic(C.CurrentTemperature).onGet(temperature);
  }
}

export default (api) => api.registerPlatform(PLATFORM, SmartHomePlatform);

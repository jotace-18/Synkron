import { ConsoleLogger, Logger } from '@nestjs/common';
import { connectRabbitmq } from './rabbitmq-connection';
import {
  declareMonitoringEventQueue,
  MONITORING_EVENT_QUEUE,
} from './monitoring-event-queue';

const logger = new ConsoleLogger('MonitoringRabbitMQSetup', { json: true });

export async function setupRabbitmq(): Promise<void> {
  const connection = await connectRabbitmq();

  try {
    const channel = await connection.createChannel();

    channel.on('error', () => {
      logger.error('Error en el canal de preparación de Monitoring');
    });

    await declareMonitoringEventQueue(channel);
    logger.log(`Cola disponible: ${MONITORING_EVENT_QUEUE}`);
  } finally {
    await connection.close();
  }
}

if (require.main === module) {
  Logger.overrideLogger(logger);

  void setupRabbitmq().catch(() => {
    logger.error('No se pudo preparar RabbitMQ para Monitoring');
    process.exitCode = 1;
  });
}

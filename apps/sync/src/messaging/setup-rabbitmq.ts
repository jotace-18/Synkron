import { ConsoleLogger, Logger } from '@nestjs/common';
import { connectRabbitmq } from './rabbitmq-connection';
import { declareSyncRunQueue } from './sync-run-queue';
import { SYNC_RUN_QUEUE } from './sync-run-message';
import {
  declareSyncEventExchange,
  SYNC_EVENT_EXCHANGE,
} from './sync-event-exchange';
import {
  declareSyncEventInspectionQueue,
  SYNC_EVENT_INSPECTION_QUEUE,
} from './sync-event-queue';

const logger = new ConsoleLogger('SyncRabbitMQSetup', { json: true });

export async function setupRabbitmq(): Promise<void> {
  const connection = await connectRabbitmq();

  try {
    const channel = await connection.createChannel();

    channel.on('error', () => {
      logger.error('Error en el canal de preparación de RabbitMQ');
    });

    await declareSyncRunQueue(channel);
    logger.log(`Cola disponible: ${SYNC_RUN_QUEUE}`);
    await declareSyncEventExchange(channel);
    logger.log(`Exchange disponible: ${SYNC_EVENT_EXCHANGE}`);
    await declareSyncEventInspectionQueue(channel);
    logger.log(`Cola disponible: ${SYNC_EVENT_INSPECTION_QUEUE}`);
  } finally {
    await connection.close();
  }
}

if (require.main === module) {
  Logger.overrideLogger(logger);

  void setupRabbitmq().catch(() => {
    logger.error('No se pudo preparar RabbitMQ');
    process.exitCode = 1;
  });
}

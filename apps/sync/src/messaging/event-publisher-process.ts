import { ConsoleLogger, Logger } from '@nestjs/common';
import { DatabaseService } from '../database/database.service';
import { EventOutboxService } from './event-outbox.service';
import { openEventPublisher, publishSyncEvent } from './event-publisher';
import { runPublisherLoop } from './publisher-loop';

const logger = new ConsoleLogger('SyncEventPublisher', { json: true });

export async function runEventPublisherProcess(
  signal: AbortSignal,
): Promise<void> {
  const database = new DatabaseService();

  try {
    const { connection, channel } = await openEventPublisher();

    try {
      const outbox = new EventOutboxService(database);

      logger.log('Publicador de eventos activo');

      await runPublisherLoop(
        () => outbox.publishNext((event) => publishSyncEvent(channel, event)),
        signal,
      );
    } finally {
      await connection.close();
    }
  } finally {
    await database.onModuleDestroy();
  }
}

if (require.main === module) {
  Logger.overrideLogger(logger);

  const controller = new AbortController();
  const stop = () => controller.abort();

  process.on('SIGTERM', stop);
  process.on('SIGINT', stop);

  void runEventPublisherProcess(controller.signal)
    .catch(() => {
      logger.error('El publicador de eventos se ha detenido por un error');
      process.exitCode = 1;
    })
    .finally(() => {
      process.off('SIGTERM', stop);
      process.off('SIGINT', stop);
    });
}
